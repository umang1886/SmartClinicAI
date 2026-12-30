import logging
import json
import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db, get_engine
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.communications import (
    CallRequestResponse,
    CommunicationConsentResponse,
    CommunicationConsentUpdate,
)
from app.services.communications import (
    public_webhook_url,
    start_outbound_call,
    verify_twilio_signature,
    voice_parser_configuration,
)
from app.services.jobs import run_due_jobs, schedule_reminder_retry
from app.services.voice_booking import handle_booking_voice_turn

router = APIRouter(tags=["communications"])
logger = logging.getLogger(__name__)
patient_profile = Annotated[AuthProfile, Depends(require_role("patient"))]
database_session = Annotated[Session, Depends(get_db)]


@router.post("/me/consents/communications", response_model=CommunicationConsentResponse)
def update_communication_consents(
    payload: CommunicationConsentUpdate,
    profile: patient_profile,
    db: database_session,
) -> CommunicationConsentResponse:
    result = db.execute(
        text(
            """
            update public.patients
            set consent_calls = :consent_calls, consent_whatsapp = :consent_whatsapp
            where user_id = :user_id
            returning consent_calls, consent_whatsapp, id
            """
        ),
        {
            "consent_calls": payload.consent_calls,
            "consent_whatsapp": payload.consent_whatsapp,
            "user_id": profile.id,
        },
    ).mappings().one_or_none()
    if result is None:
        db.rollback()
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'patient.communication_consent.updated', 'patient', :patient_id)
            """
        ),
        {"user_id": profile.id, "patient_id": result["id"]},
    )
    db.commit()
    return CommunicationConsentResponse(
        consent_calls=result["consent_calls"],
        consent_whatsapp=result["consent_whatsapp"],
    )


def _dispatch_due_jobs_after_response() -> None:
    with Session(get_engine()) as background_db:
        counts = run_due_jobs(background_db)
    logger.info(
        "Post-booking job dispatch completed: claimed=%s completed=%s failed=%s",
        counts["claimed"],
        counts["completed"],
        counts["failed"],
    )


@router.post("/me/ai-call", response_model=CallRequestResponse, status_code=202)
def request_voice_booking_call(
    profile: patient_profile,
    db: database_session,
) -> CallRequestResponse:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    patient = db.execute(
        text(
            """
            select phone, consent_calls
            from public.patients
            where id = :patient_id and user_id = :user_id
            """
        ),
        {"patient_id": profile.patient_id, "user_id": profile.id},
    ).mappings().one_or_none()
    if patient is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    if not patient["consent_calls"]:
        raise APIError(403, "CALL_CONSENT_REQUIRED", "Enable appointment-call consent in your profile first.")
    recent_call = db.execute(
        text(
            """
            select 1
            from public.call_logs
            where patient_id = :patient_id
              and direction = 'outbound'
              and status in ('requested', 'queued', 'in-progress', 'in_progress')
              and created_at > now() - interval '15 minutes'
            limit 1
            """
        ),
        {"patient_id": profile.patient_id},
    ).scalar_one_or_none()
    if recent_call:
        raise APIError(409, "VOICE_CALL_ALREADY_REQUESTED", "An appointment call is already in progress or was recently requested.")
    settings = get_settings()
    if settings.voice_provider == "twilio":
        voice_parser_configuration(settings)
    webhook_url = ""
    callback_url = ""
    if settings.voice_provider == "twilio":
        webhook_url = public_webhook_url("webhooks/twilio/voice")
        callback_url = public_webhook_url("webhooks/twilio/status")
    session_id = db.execute(
        text(
            """
            insert into public.call_logs (patient_id, direction, status, session_data)
            values (
                :patient_id,
                'outbound',
                'requested',
                CAST(:session_data AS jsonb)
            )
            returning id
            """
        ),
        {
            "patient_id": profile.patient_id,
            "session_data": json.dumps({"kind": "booking", "step": "language", "attempts": 0}),
        },
    ).scalar_one()
    db.commit()
    if settings.voice_provider == "twilio":
        webhook_url = f"{webhook_url}?session_id={session_id}"
        callback_url = f"{callback_url}?session_id={session_id}"
    try:
        provider_call_id = start_outbound_call(str(patient["phone"]), webhook_url, callback_url)
    except APIError as error:
        db.execute(
            text("update public.call_logs set status = 'failed', outcome = :outcome where id = :session_id"),
            {"outcome": str(error.detail.get("code", "VOICE_PROVIDER_ERROR")), "session_id": session_id},
        )
        db.commit()
        raise
    mock = provider_call_id.startswith("mock-")
    db.execute(
        text(
            """
            update public.call_logs
            set provider_call_id = :provider_call_id,
                status = case when :is_mock then 'mock' else 'requested' end
            where id = :session_id
            """
        ),
        {"provider_call_id": provider_call_id, "is_mock": mock, "session_id": session_id},
    )
    db.commit()
    return CallRequestResponse(
        call_id=session_id,
        status="mock" if mock else "requested",
        message=(
            "Development mode recorded the call request; configure Twilio for a real call."
            if mock
            else "We will call your verified mobile number shortly."
        ),
    )


async def _twilio_form(
    request: Request,
    signature: str | None,
) -> dict[str, str]:
    form = await request.form()
    parameters = {str(key): str(value) for key, value in form.multi_items()}
    settings = get_settings()
    if settings.voice_provider == "mock" and settings.app_env in {"development", "test"}:
        return parameters
    if settings.voice_provider != "twilio":
        raise APIError(503, "VOICE_PROVIDER_UNAVAILABLE", "Twilio voice webhooks are not enabled.")
    url = f"{settings.public_api_url}{request.url.path}" if settings.public_api_url else ""
    if request.url.query:
        url = f"{url}?{request.url.query}"
    if not verify_twilio_signature(url, parameters, signature):
        raise APIError(403, "TWILIO_SIGNATURE_INVALID", "The voice webhook signature is invalid.")
    return parameters


@router.post("/webhooks/twilio/voice", response_class=Response)
async def twilio_voice_webhook(
    request: Request,
    session_id: UUID,
    db: database_session,
    background_tasks: BackgroundTasks,
    signature: Annotated[str | None, Header(alias="X-Twilio-Signature")] = None,
) -> Response:
    parameters = await _twilio_form(request, signature)
    speech_result = parameters.get("SpeechResult", "").strip()
    digits = parameters.get("Digits", "").strip()
    speech = speech_result or digits
    confidence = parameters.get("Confidence")
    try:
        confidence_score = float(confidence) if confidence else None
    except ValueError:
        confidence_score = None
    if confidence_score is not None and not 0 <= confidence_score <= 1:
        confidence_score = None
    logger.warning(
        "Twilio voice input received: type=%s present=%s confidence=%s",
        "speech" if speech_result else "dtmf" if digits else "empty",
        bool(speech),
        confidence_score,
    )
    action_url = public_webhook_url(f"webhooks/twilio/voice?session_id={session_id}")
    def schedule_booking_notification_dispatch() -> None:
        background_tasks.add_task(_dispatch_due_jobs_after_response)

    twiml = handle_booking_voice_turn(
        db,
        session_id,
        speech,
        action_url,
        on_appointment_booked=schedule_booking_notification_dispatch,
    )
    return Response(content=twiml, media_type="application/xml")


@router.post("/webhooks/twilio/status", status_code=204)
async def twilio_status_webhook(
    request: Request,
    session_id: UUID,
    db: database_session,
    signature: Annotated[str | None, Header(alias="X-Twilio-Signature")] = None,
) -> Response:
    parameters = await _twilio_form(request, signature)
    status = parameters.get("CallStatus", "").strip().lower()
    if not status:
        raise APIError(422, "TWILIO_STATUS_MISSING", "Twilio did not include a call status.")
    db.execute(
        text(
            """
            update public.call_logs
            set status = :status,
                started_at = coalesce(started_at, case when :status in ('in-progress', 'completed') then now() end),
                ended_at = case when :status in ('completed', 'no-answer', 'busy', 'failed', 'canceled') then now() else ended_at end,
                outcome = :status
            where id = :session_id
            """
        ),
        {"status": status, "session_id": session_id},
    )
    schedule_reminder_retry(db, session_id, status)
    db.commit()
    return Response(status_code=204)


@router.post("/internal/jobs/run")
def run_scheduled_jobs(
    db: database_session,
    secret: Annotated[str | None, Header(alias="X-Jobs-Secret")] = None,
) -> dict[str, int]:
    configured_secret = get_settings().jobs_secret
    if not configured_secret:
        raise APIError(503, "JOBS_SECRET_UNCONFIGURED", "Configure JOBS_SECRET before enabling the jobs runner.")
    if secret is None or not hmac.compare_digest(secret, configured_secret):
        raise APIError(403, "JOBS_SECRET_INVALID", "The jobs runner secret is invalid.")
    return run_due_jobs(db)
