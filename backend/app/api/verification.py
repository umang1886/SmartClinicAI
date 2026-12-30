import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.laboratory import (
    VerificationChallengeResponse,
    VerificationConfirm,
    VerificationGrantResponse,
    VerificationRequest,
    VerifiedOrderItem,
    VisitPurpose,
)
from app.schemas.pharmacy import PharmacyPrescriptionItem, PharmacyVerificationGrantResponse
from app.services.laboratory import (
    derive_portal_verification_code,
    hash_verification_code,
    mask_phone,
    verification_code_matches,
)
from app.services.notifications import deliver_verification_otp

router = APIRouter(prefix="/verification", tags=["verification"])
verification_staff_role = require_role("lab_staff", "pharmacist")
verification_staff_profile = Annotated[AuthProfile, Depends(verification_staff_role)]
database_session = Annotated[Session, Depends(get_db)]
OTP_LIFETIME = timedelta(minutes=5)
OTP_RESEND_DELAY = timedelta(seconds=60)
OTP_MAX_ATTEMPTS = 5
GRANT_LIFETIME = timedelta(minutes=30)


def _patient_and_phone(db: Session, patient_code: str) -> dict[str, object]:
    patient = db.execute(
        text(
            """
            select id, patient_code, full_name, phone, consent_whatsapp
            from public.patients
            where patient_code = :patient_code
            """
        ),
        {"patient_code": patient_code},
    ).mappings().one_or_none()
    if patient is None:
        raise APIError(404, "PATIENT_NOT_FOUND", "Patient ID was not found.")
    return dict(patient)


def _active_visit(db: Session, patient_id: UUID, purpose: VisitPurpose) -> dict[str, object]:
    if purpose == "lab":
        query = """
            select visit.id, visit.visit_code
            from public.visits as visit
            where visit.patient_id = :patient_id
              and visit.status not in ('paid', 'cancelled')
              and exists (
                  select 1 from public.lab_order_items as order_item
                  where order_item.visit_id = visit.id
              )
            order by visit.created_at desc
            limit 1
            """
    else:
        query = """
            select visit.id, visit.visit_code
            from public.visits as visit
            join public.prescriptions as prescription on prescription.visit_id = visit.id
            where visit.patient_id = :patient_id
              and visit.status not in ('paid', 'cancelled')
              and prescription.approved_at is not null
              and exists (
                  select 1 from public.prescription_items as item
                  where item.prescription_id = prescription.id
              )
            order by visit.created_at desc
            limit 1
            """
    visit = db.execute(text(query), {"patient_id": patient_id}).mappings().one_or_none()
    if visit is None:
        if purpose == "lab":
            raise APIError(404, "LAB_VISIT_NOT_FOUND", "No active visit with lab orders was found for this patient.")
        raise APIError(404, "PHARMACY_VISIT_NOT_FOUND", "No active visit with an approved prescription was found for this patient.")
    return dict(visit)


def _require_matching_staff_role(profile: AuthProfile, purpose: VisitPurpose) -> None:
    expected_role = "lab_staff" if purpose == "lab" else "pharmacist"
    if profile.role != expected_role:
        raise APIError(403, "VERIFICATION_ROLE_MISMATCH", "This verification purpose is not available to your staff role.")


@router.post("/request", response_model=VerificationChallengeResponse)
def request_lab_verification(
    payload: VerificationRequest,
    profile: verification_staff_profile,
    db: database_session,
) -> VerificationChallengeResponse:
    _require_matching_staff_role(profile, payload.purpose)
    settings = get_settings()
    if not settings.supabase_service_role_key:
        raise APIError(503, "OTP_UNAVAILABLE", "Verification is not configured.")
    if settings.verification_otp_channel not in {"sms", "whatsapp", "terminal", "patient_portal"}:
        raise APIError(
            503,
            "VERIFICATION_OTP_CHANNEL_INVALID",
            "Set VERIFICATION_OTP_CHANNEL to patient_portal, sms, whatsapp, or terminal.",
        )
    if settings.verification_otp_channel == "terminal" and settings.app_env not in {"development", "test"}:
        raise APIError(
            503,
            "TERMINAL_OTP_DISABLED",
            "Terminal verification codes are disabled outside development and test.",
        )
    patient = _patient_and_phone(db, payload.patient_code)
    if settings.verification_otp_channel == "whatsapp" and not patient.get("consent_whatsapp"):
        raise APIError(
            403,
            "WHATSAPP_CONSENT_REQUIRED",
            "The patient must enable WhatsApp verification messages before requesting a code.",
        )
    _active_visit(db, patient["id"], payload.purpose)
    previous = db.execute(
        text(
            """
            select id, last_sent_at
            from public.otp_challenges
            where patient_id = :patient_id and requested_by = :requested_by
              and purpose = :purpose and consumed_at is null and expires_at > now()
            order by created_at desc
            limit 1
            for update
            """
        ),
        {"patient_id": patient["id"], "requested_by": profile.id, "purpose": payload.purpose},
    ).mappings().one_or_none()
    if previous is not None:
        retry_at = previous["last_sent_at"] + OTP_RESEND_DELAY
        seconds_left = int((retry_at - datetime.now(timezone.utc)).total_seconds())
        if seconds_left > 0:
            db.rollback()
            raise APIError(429, "OTP_RESEND_TOO_SOON", f"Request another code in {seconds_left} seconds.")

    challenge_id = uuid4()
    if settings.verification_otp_channel == "patient_portal":
        code = derive_portal_verification_code(challenge_id, settings.supabase_service_role_key)
    else:
        code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = hash_verification_code(challenge_id, code, settings.supabase_service_role_key)
    db.execute(
        text(
            """
            insert into public.otp_challenges (
                id, patient_id, requested_by, purpose, code_hash, expires_at, last_sent_at
            )
            values (
                :id, :patient_id, :requested_by, :purpose, :code_hash,
                :expires_at, now()
            )
            """
        ),
        {
            "id": challenge_id,
            "patient_id": patient["id"],
            "requested_by": profile.id,
            "purpose": payload.purpose,
            "code_hash": code_hash,
            "expires_at": datetime.now(timezone.utc) + OTP_LIFETIME,
        },
    )
    deliver_verification_otp(
        db,
        patient["id"],
        str(patient["phone"]),
        code,
        payload.purpose,
    )
    db.commit()
    return VerificationChallengeResponse(
        masked_phone=mask_phone(str(patient["phone"])),
        delivery_channel=settings.verification_otp_channel,
        expires_in_seconds=int(OTP_LIFETIME.total_seconds()),
        resend_after_seconds=int(OTP_RESEND_DELAY.total_seconds()),
    )


@router.post(
    "/confirm",
    response_model=VerificationGrantResponse | PharmacyVerificationGrantResponse,
)
def confirm_lab_verification(
    payload: VerificationConfirm,
    profile: verification_staff_profile,
    db: database_session,
) -> VerificationGrantResponse | PharmacyVerificationGrantResponse:
    _require_matching_staff_role(profile, payload.purpose)
    settings = get_settings()
    if not settings.supabase_service_role_key:
        raise APIError(503, "OTP_UNAVAILABLE", "Verification is not configured.")
    patient = _patient_and_phone(db, payload.patient_code)
    challenge = db.execute(
        text(
            """
            select id, code_hash, expires_at, attempts
            from public.otp_challenges
            where patient_id = :patient_id and requested_by = :requested_by
              and purpose = :purpose and consumed_at is null
            order by created_at desc
            limit 1
            for update
            """
        ),
        {"patient_id": patient["id"], "requested_by": profile.id, "purpose": payload.purpose},
    ).mappings().one_or_none()
    if challenge is None:
        raise APIError(400, "OTP_CHALLENGE_NOT_FOUND", "Request a new verification code first.")
    if challenge["expires_at"] <= datetime.now(timezone.utc):
        db.execute(
            text("update public.otp_challenges set consumed_at = now() where id = :id"),
            {"id": challenge["id"]},
        )
        db.commit()
        raise APIError(410, "OTP_EXPIRED", "That code has expired. Request a new one.")
    if challenge["attempts"] >= OTP_MAX_ATTEMPTS:
        db.rollback()
        raise APIError(429, "OTP_ATTEMPTS_EXHAUSTED", "Too many incorrect codes. Request a new one.")
    if not verification_code_matches(
        challenge["id"],
        payload.code,
        settings.supabase_service_role_key,
        challenge["code_hash"],
    ):
        db.execute(
            text(
                """
                update public.otp_challenges
                set attempts = attempts + 1,
                    consumed_at = case when attempts + 1 >= :max_attempts then now() else consumed_at end
                where id = :id
                """
            ),
            {"id": challenge["id"], "max_attempts": OTP_MAX_ATTEMPTS},
        )
        db.commit()
        raise APIError(400, "INVALID_OTP", "That verification code is incorrect.")

    visit = _active_visit(db, patient["id"], payload.purpose)
    grant = db.execute(
        text(
            """
            insert into public.verification_grants (
                staff_user_id, patient_id, visit_id, purpose, expires_at
            )
            values (
                :staff_user_id, :patient_id, :visit_id, :purpose, now() + interval '30 minutes'
            )
            returning id, expires_at
            """
        ),
        {
            "staff_user_id": profile.id,
            "patient_id": patient["id"],
            "visit_id": visit["id"],
            "purpose": payload.purpose,
        },
    ).mappings().one()
    if payload.purpose == "lab":
        orders = db.execute(
            text(
                """
                select item.id, test.name, test.code, item.price_paise,
                       item.status, item.status_reason
                from public.lab_order_items as item
                join public.lab_tests as test on test.id = item.lab_test_id
                where item.visit_id = :visit_id
                order by test.name
                """
            ),
            {"visit_id": visit["id"]},
        ).mappings().all()
    else:
        orders = db.execute(
            text(
                """
                select item.id, item.medicine_id, medicine.name as medicine_name,
                       medicine.manufacturer, medicine.unit, item.dosage, item.frequency,
                       item.duration, item.quantity, item.instructions, item.status,
                       item.status_reason,
                       coalesce((
                           select sum(batch.qty_available)
                           from public.medicine_batches as batch
                           where batch.medicine_id = medicine.id
                             and batch.expiry_date > current_date
                       ), 0) as available_quantity
                from public.prescriptions as prescription
                join public.prescription_items as item on item.prescription_id = prescription.id
                join public.medicines as medicine on medicine.id = item.medicine_id
                where prescription.visit_id = :visit_id
                order by medicine.name
                """
            ),
            {"visit_id": visit["id"]},
        ).mappings().all()
    db.execute(
        text("update public.otp_challenges set consumed_at = now() where id = :id"),
        {"id": challenge["id"]},
    )
    db.commit()
    if payload.purpose == "pharmacy":
        return PharmacyVerificationGrantResponse(
            grant_id=grant["id"],
            visit_id=visit["id"],
            visit_code=str(visit["visit_code"]),
            patient_code=str(patient["patient_code"]),
            patient_name=str(patient["full_name"]),
            expires_at=grant["expires_at"],
            prescriptions=[PharmacyPrescriptionItem.model_validate(dict(order)) for order in orders],
        )
    return VerificationGrantResponse(
        grant_id=grant["id"],
        visit_id=visit["id"],
        visit_code=str(visit["visit_code"]),
        patient_code=str(patient["patient_code"]),
        patient_name=str(patient["full_name"]),
        expires_at=grant["expires_at"],
        orders=[VerifiedOrderItem.model_validate(dict(order)) for order in orders],
    )
