from datetime import date, timedelta
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.ai import AIConsentResponse, AIConsentUpdate, ReportExplanation
from app.schemas.appointments import (
    AppointmentCreate,
    AppointmentSlot,
    AppointmentSlotSuggestion,
    DoctorOption,
    PatientAppointment,
    PatientProfile,
    PatientProfileUpdate,
)
from app.schemas.laboratory import PatientReport, PatientVisitVerificationCode, SignedReportURL
from app.services.appointments import appointment_conflict, available_slots, slot_availability, validate_slot
from app.services.ai_reports import build_report_explanation, extract_sanitized_report_text
from app.services.gemini import configured_gemini_model, explain_sanitized_report
from app.services.laboratory import derive_portal_verification_code
from app.services.notifications import schedule_appointment_notifications
from app.services.storage import SIGNED_URL_TTL_SECONDS, create_signed_url, download_report_pdf

router = APIRouter(tags=["patient"])
patient_role = require_role("patient")
patient_profile = Annotated[AuthProfile, Depends(patient_role)]
database_session = Annotated[Session, Depends(get_db)]


@router.get("/me/profile", response_model=PatientProfile)
def get_patient_profile(profile: patient_profile, db: database_session) -> PatientProfile:
    result = db.execute(
        text(
            """
            select id, patient_code, full_name, phone, email, dob, gender, allergies, conditions,
                   consent_ai, consent_calls, consent_whatsapp
            from public.patients
            where user_id = :user_id
            """
        ),
        {"user_id": profile.id},
    ).mappings().one_or_none()
    if result is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    return PatientProfile.model_validate(dict(result))


@router.get("/me/verification-codes", response_model=list[PatientVisitVerificationCode])
def list_patient_verification_codes(
    profile: patient_profile,
    db: database_session,
) -> list[PatientVisitVerificationCode]:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    settings = get_settings()
    if not settings.supabase_service_role_key:
        raise APIError(503, "OTP_UNAVAILABLE", "Verification is not configured.")
    if settings.verification_otp_channel != "patient_portal":
        return []
    rows = db.execute(
        text(
            """
            select id, purpose, expires_at
            from public.otp_challenges
            where patient_id = :patient_id
              and consumed_at is null
              and expires_at > now()
            order by created_at desc
            """
        ),
        {"patient_id": profile.patient_id},
    ).mappings().all()
    return [
        PatientVisitVerificationCode(
            id=row["id"],
            purpose=row["purpose"],
            code=derive_portal_verification_code(row["id"], settings.supabase_service_role_key),
            expires_at=row["expires_at"],
        )
        for row in rows
    ]


@router.get("/me/reports", response_model=list[PatientReport])
def list_patient_reports(profile: patient_profile, db: database_session) -> list[PatientReport]:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    rows = db.execute(
        text(
            """
            select report.id, visit.visit_code, report.uploaded_at, explanation.summary as ai_summary,
                   coalesce(
                       array_agg(distinct test.name) filter (where test.name is not null),
                       array[]::text[]
                   ) as test_names
            from public.lab_reports as report
            join public.visits as visit on visit.id = report.visit_id
            left join public.ai_explanations as explanation on explanation.report_id = report.id
            left join public.lab_report_items as report_item on report_item.report_id = report.id
            left join public.lab_order_items as order_item on order_item.id = report_item.order_item_id
            left join public.lab_tests as test on test.id = order_item.lab_test_id
            where report.patient_id = :patient_id
            group by report.id, visit.visit_code, explanation.summary
            order by report.uploaded_at desc
            """
        ),
        {"patient_id": profile.patient_id},
    ).mappings().all()
    return [PatientReport.model_validate(dict(row)) for row in rows]


@router.post("/me/consents/ai", response_model=AIConsentResponse)
def update_patient_ai_consent(
    payload: AIConsentUpdate,
    profile: patient_profile,
    db: database_session,
) -> AIConsentResponse:
    result = db.execute(
        text(
            """
            update public.patients
            set consent_ai = :consent_ai
            where user_id = :user_id
            returning consent_ai
            """
        ),
        {"consent_ai": payload.consent_ai, "user_id": profile.id},
    ).mappings().one_or_none()
    if result is None:
        db.rollback()
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            select :user_id, 'patient.ai_consent.updated', 'patient', id
            from public.patients where user_id = :user_id
            """
        ),
        {"user_id": profile.id},
    )
    db.commit()
    return AIConsentResponse(consent_ai=result["consent_ai"])


@router.post("/me/reports/{report_id}/explain", response_model=ReportExplanation)
def explain_patient_report(
    report_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> ReportExplanation:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    consent = db.execute(
        text("select consent_ai from public.patients where id = :patient_id and user_id = :user_id"),
        {"patient_id": profile.patient_id, "user_id": profile.id},
    ).scalar_one_or_none()
    if consent is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    if not consent:
        raise APIError(403, "AI_CONSENT_REQUIRED", "Give optional AI-processing consent in your patient profile first.")
    report = db.execute(
        text(
            """
            select file_path
            from public.lab_reports
            where id = :report_id and patient_id = :patient_id
            for update
            """
        ),
        {"report_id": report_id, "patient_id": profile.patient_id},
    ).mappings().one_or_none()
    if report is None:
        db.rollback()
        raise APIError(404, "REPORT_NOT_FOUND", "Report not found.")
    existing = db.execute(
        text(
            """
            select extracted_json, status
            from public.ai_explanations
            where report_id = :report_id
            """
        ),
        {"report_id": report_id},
    ).mappings().one_or_none()
    if existing is not None and existing["status"] == "completed":
        cached_data = existing["extracted_json"]
        if isinstance(cached_data, str):
            try:
                cached_data = json.loads(cached_data)
            except json.JSONDecodeError as error:
                db.rollback()
                raise APIError(503, "AI_CACHE_INVALID", "The saved explanation is unreadable. Retry the explanation.") from error
        try:
            result = ReportExplanation.model_validate(cached_data)
        except (ValidationError, TypeError) as error:
            db.rollback()
            raise APIError(503, "AI_CACHE_INVALID", "The saved explanation is invalid. Retry the explanation.") from error
        db.commit()
        return result.model_copy(update={"cached": True})
    if existing is not None and existing["status"] == "pending":
        db.rollback()
        raise APIError(409, "AI_EXPLANATION_IN_PROGRESS", "This report is already being explained. Try again shortly.")
    model = configured_gemini_model()
    db.execute(
        text(
            """
            insert into public.ai_explanations (report_id, status, model)
            values (:report_id, 'pending', :model)
            on conflict (report_id) do update
            set extracted_json = null, summary = null, model = excluded.model, status = 'pending'
            """
        ),
        {"report_id": report_id, "model": model},
    )
    db.commit()
    try:
        pdf_content = download_report_pdf(str(report["file_path"]))
        report_text = extract_sanitized_report_text(pdf_content)
        model_result, model = explain_sanitized_report(report_text)
        explanation = build_report_explanation(report_id, model_result)
    except APIError:
        db.execute(
            text("update public.ai_explanations set status = 'failed' where report_id = :report_id"),
            {"report_id": report_id},
        )
        db.commit()
        raise
    serialized = json.dumps(explanation.model_dump(mode="json", exclude={"cached"}))
    db.execute(
        text(
            """
            update public.ai_explanations
            set extracted_json = cast(:extracted_json as jsonb),
                summary = :summary, model = :model, status = 'completed'
            where report_id = :report_id
            """
        ),
        {
            "extracted_json": serialized,
            "summary": explanation.summary,
            "model": model,
            "report_id": report_id,
        },
    )
    db.commit()
    return explanation


@router.get("/me/reports/{report_id}/download-url", response_model=SignedReportURL)
def get_patient_report_download_url(
    report_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> SignedReportURL:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    report = db.execute(
        text(
            """
            select file_path from public.lab_reports
            where id = :report_id and patient_id = :patient_id
            """
        ),
        {"report_id": report_id, "patient_id": profile.patient_id},
    ).mappings().one_or_none()
    if report is None:
        raise APIError(404, "REPORT_NOT_FOUND", "Report not found.")
    return SignedReportURL(
        url=create_signed_url(str(report["file_path"])),
        expires_in_seconds=SIGNED_URL_TTL_SECONDS,
    )


@router.post("/me/profile", response_model=PatientProfile)
def update_patient_profile(
    payload: PatientProfileUpdate,
    profile: patient_profile,
    db: database_session,
) -> PatientProfile:
    patient = db.execute(
        text(
            """
            update public.patients
            set full_name = :full_name, email = :email, dob = :dob, gender = :gender
            where user_id = :user_id
            returning id, patient_code, full_name, phone, email, dob, gender, allergies, conditions,
                      consent_ai, consent_calls, consent_whatsapp
            """
        ),
        {
            "full_name": payload.full_name,
            "email": str(payload.email),
            "dob": payload.dob,
            "gender": payload.gender,
            "user_id": profile.id,
        },
    ).mappings().one_or_none()
    if patient is None:
        db.rollback()
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    db.execute(
        text(
            """
            update public.profiles
            set full_name = :full_name, email = :email
            where id = :user_id and role = 'patient'
            """
        ),
        {
            "full_name": payload.full_name,
            "email": str(payload.email),
            "user_id": profile.id,
        },
    )
    db.commit()
    return PatientProfile.model_validate(dict(patient))


@router.get(
    "/doctors",
    response_model=list[DoctorOption],
    dependencies=[Depends(require_role("patient", "receptionist"))],
)
def list_doctors(
    db: database_session,
) -> list[DoctorOption]:
    rows = db.execute(
        text(
            """
            select d.id, p.full_name, d.speciality, d.consultation_fee_paise
            from public.doctors as d
            join public.profiles as p on p.id = d.user_id
            where p.is_active = true
            order by d.speciality, p.full_name
            """
        )
    ).mappings().all()
    return [DoctorOption.model_validate(dict(row)) for row in rows]


@router.get(
    "/doctors/{doctor_id}/slots",
    response_model=list[AppointmentSlot],
    dependencies=[Depends(require_role("patient", "receptionist"))],
)
def list_doctor_slots(
    doctor_id: UUID,
    appointment_date: Annotated[date, Query(alias="date")],
    db: database_session,
) -> list[AppointmentSlot]:
    doctor_exists = db.execute(
        text(
            """
            select 1 from public.doctors as d
            join public.profiles as p on p.id = d.user_id
            where d.id = :doctor_id and p.is_active = true
            """
        ),
        {"doctor_id": doctor_id},
    ).scalar_one_or_none()
    if not doctor_exists:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")
    return [
        AppointmentSlot.model_validate(slot)
        for slot in slot_availability(db, doctor_id, appointment_date)
    ]


@router.get(
    "/doctors/{doctor_id}/slots/next",
    response_model=list[AppointmentSlotSuggestion],
    dependencies=[Depends(require_role("patient", "receptionist"))],
)
def list_next_available_doctor_slots(
    doctor_id: UUID,
    appointment_date: Annotated[date, Query(alias="date")],
    db: database_session,
    limit: Annotated[int, Query(ge=1, le=5)] = 3,
) -> list[AppointmentSlotSuggestion]:
    doctor_exists = db.execute(
        text(
            """
            select 1 from public.doctors as d
            join public.profiles as p on p.id = d.user_id
            where d.id = :doctor_id and p.is_active = true
            """
        ),
        {"doctor_id": doctor_id},
    ).scalar_one_or_none()
    if not doctor_exists:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")
    suggestions: list[AppointmentSlotSuggestion] = []
    for day_offset in range(1, 15):
        suggested_date = appointment_date + timedelta(days=day_offset)
        for slot in available_slots(db, doctor_id, suggested_date):
            suggestions.append(
                AppointmentSlotSuggestion.model_validate({**slot, "slot_date": suggested_date})
            )
            if len(suggestions) == limit:
                return suggestions
    return suggestions


def _appointment_response(db: Session, appointment_id: UUID) -> PatientAppointment:
    row = db.execute(
        text(
            """
            select a.id, a.doctor_id, p.full_name as doctor_name, d.speciality,
                   a.starts_at, a.reason, a.status
            from public.appointments as a
            join public.doctors as d on d.id = a.doctor_id
            join public.profiles as p on p.id = d.user_id
            where a.id = :appointment_id
            """
        ),
        {"appointment_id": appointment_id},
    ).mappings().one()
    return PatientAppointment.model_validate(dict(row))


@router.post("/me/appointments", response_model=PatientAppointment, status_code=201)
def create_patient_appointment(
    payload: AppointmentCreate,
    profile: patient_profile,
    db: database_session,
) -> PatientAppointment:
    patient_id = db.execute(
        text("select id from public.patients where user_id = :user_id"),
        {"user_id": profile.id},
    ).scalar_one_or_none()
    if patient_id is None:
        db.rollback()
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before booking.")
    doctor = db.execute(
        text(
            """
            select 1 from public.doctors as d
            join public.profiles as p on p.id = d.user_id
            where d.id = :doctor_id and p.is_active = true
            """
        ),
        {"doctor_id": payload.doctor_id},
    ).scalar_one_or_none()
    if not doctor:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")

    starts_at = validate_slot(db, payload.doctor_id, payload.starts_at)
    try:
        appointment_id = db.execute(
            text(
                """
                insert into public.appointments (patient_id, doctor_id, starts_at, reason, source)
                values (:patient_id, :doctor_id, :starts_at, :reason, 'form')
                returning id
                """
            ),
            {
                "patient_id": patient_id,
                "doctor_id": payload.doctor_id,
                "starts_at": starts_at,
                "reason": payload.reason,
            },
        ).scalar_one()
        appointment = _appointment_response(db, appointment_id)
        schedule_appointment_notifications(db, appointment_id)
        db.commit()
        return appointment
    except IntegrityError as error:
        db.rollback()
        if appointment_conflict(error):
            raise APIError(409, "SLOT_FULL", "This slot is full. Choose another available time.") from error
        raise APIError(409, "APPOINTMENT_CONFLICT", "The appointment could not be saved. Refresh and try again.") from error


@router.get("/me/appointments", response_model=list[PatientAppointment])
def list_patient_appointments(
    profile: patient_profile,
    db: database_session,
) -> list[PatientAppointment]:
    rows = db.execute(
        text(
            """
            select a.id, a.doctor_id, p.full_name as doctor_name, d.speciality,
                   a.starts_at, a.reason, a.status
            from public.appointments as a
            join public.doctors as d on d.id = a.doctor_id
            join public.profiles as p on p.id = d.user_id
            join public.patients as patient on patient.id = a.patient_id
            where patient.user_id = :user_id
            order by a.starts_at desc
            """
        ),
        {"user_id": profile.id},
    ).mappings().all()
    return [PatientAppointment.model_validate(dict(row)) for row in rows]
