import hmac
import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.core.ids import next_patient_code
from app.core.security import get_current_profile
from app.schemas.auth import (
    AuthMeResponse,
    AuthProfile,
    AuthSessionResponse,
    OtpStartResponse,
    PatientLoginRequest,
    PatientRegistrationVerifyRequest,
    PasswordResetRequest,
    PhoneRequest,
    RefreshSessionRequest,
    StaffOtpRequest,
    StaffOtpVerifyRequest,
)
from app.services.auth_tokens import (
    ACCESS_TOKEN_SECONDS,
    REFRESH_TOKEN_DAYS,
    create_access_token,
    create_refresh_token,
    hash_otp_approval,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.services.communications import check_phone_verification, start_phone_verification
from app.services.laboratory import mask_phone

router = APIRouter(tags=["auth"])
INDIA_TIME = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)
database_session = Annotated[Session, Depends(get_db)]
PROFILE_SELECT = """
    select p.id, p.role, p.full_name, p.email, p.is_active,
           patient.id as patient_id, patient.patient_code
    from public.profiles as p
    left join public.patients as patient on patient.user_id = p.id
"""
OTP_PURPOSES = {"patient_registration", "staff_login", "password_reset"}
OTP_COOLDOWN_SECONDS = 60
OTP_LIFETIME_MINUTES = 10
OTP_MAX_ATTEMPTS = 5


def _profile_response(profile: AuthProfile) -> AuthMeResponse:
    return AuthMeResponse(
        id=profile.id,
        role=profile.role,
        full_name=profile.full_name,
        email=profile.email,
        patient_id=profile.patient_id,
        patient_code=profile.patient_code,
    )


def _profile_row(db: Session, profile_id: Any) -> dict[str, object] | None:
    result = db.execute(
        text(f"{PROFILE_SELECT} where p.id = :profile_id"),
        {"profile_id": profile_id},
    ).mappings().one_or_none()
    return dict(result) if result is not None else None


def _active_profile(row: dict[str, object] | None) -> AuthProfile:
    if row is None:
        raise APIError(401, "INVALID_CREDENTIALS", "The sign-in details could not be verified.")
    profile = AuthProfile.model_validate(row)
    if not profile.is_active:
        raise APIError(403, "ACCOUNT_INACTIVE", "This account is inactive.")
    return profile


def _issue_session(db: Session, profile: AuthProfile) -> AuthSessionResponse:
    refresh_token = create_refresh_token()
    db.execute(
        text(
            """
            insert into public.auth_refresh_tokens (profile_id, token_hash, expires_at)
            values (:profile_id, :token_hash, now() + (:ttl_days * interval '1 day'))
            """
        ),
        {
            "profile_id": profile.id,
            "token_hash": hash_refresh_token(refresh_token),
            "ttl_days": REFRESH_TOKEN_DAYS,
        },
    )
    return AuthSessionResponse(
        access_token=create_access_token(profile.id),
        refresh_token=refresh_token,
        expires_in=ACCESS_TOKEN_SECONDS,
        token_type="bearer",
        profile=_profile_response(profile),
    )


def _start_verification(db: Session, phone: str, purpose: str) -> None:
    if purpose not in OTP_PURPOSES:
        raise ValueError("Unsupported verification purpose.")
    reserved = db.execute(
        text(
            """
            insert into public.auth_otp_rate_limits
                (phone, purpose, last_sent_at, verification_sid, attempts, verified_at)
            values
                (:phone, :purpose, now(), 'pending', 0, null)
            on conflict (phone) do update
            set purpose = excluded.purpose,
                last_sent_at = now(),
                verification_sid = 'pending',
                attempts = 0,
            approved_at = null,
            approved_code_hash = null,
            verified_at = null
            where public.auth_otp_rate_limits.last_sent_at
                  <= now() - (:cooldown_seconds * interval '1 second')
            returning phone
            """
        ),
        {"phone": phone, "purpose": purpose, "cooldown_seconds": OTP_COOLDOWN_SECONDS},
    ).scalar_one_or_none()
    if reserved is None:
        db.rollback()
        raise APIError(429, "OTP_RESEND_TOO_SOON", "Wait a minute before requesting another code.")
    try:
        verification_sid = start_phone_verification(phone)
        db.execute(
            text(
                """
                update public.auth_otp_rate_limits
                set verification_sid = :verification_sid
                where phone = :phone and purpose = :purpose
                """
            ),
            {"phone": phone, "purpose": purpose, "verification_sid": verification_sid},
        )
        db.commit()
        logger.info("Twilio Verify challenge started for %s flow.", purpose)
    except Exception:
        db.rollback()
        raise


def _verify_code(db: Session, phone: str, purpose: str, code: str) -> None:
    challenge = db.execute(
        text(
            """
            select verification_sid, attempts, approved_at, approved_code_hash, verified_at, last_sent_at
            from public.auth_otp_rate_limits
            where phone = :phone and purpose = :purpose
            for update
            """
        ),
        {"phone": phone, "purpose": purpose},
    ).mappings().one_or_none()
    if challenge is None or challenge["verification_sid"] == "pending":
        db.rollback()
        logger.warning("Twilio Verify challenge missing for %s flow.", purpose)
        raise APIError(400, "OTP_CHALLENGE_NOT_FOUND", "Request a new verification code first.")
    if challenge["verified_at"] is not None:
        db.rollback()
        logger.warning("Twilio Verify code replay rejected for %s flow.", purpose)
        raise APIError(400, "OTP_ALREADY_USED", "That code has already been used. Request a new one.")
    if challenge["last_sent_at"] < datetime.now(timezone.utc) - timedelta(minutes=OTP_LIFETIME_MINUTES):
        db.rollback()
        logger.warning("Expired Twilio Verify code rejected for %s flow.", purpose)
        raise APIError(410, "OTP_EXPIRED", "That code has expired. Request a new one.")
    if int(challenge["attempts"]) >= OTP_MAX_ATTEMPTS:
        db.rollback()
        logger.warning("Twilio Verify attempt limit reached for %s flow.", purpose)
        raise APIError(429, "OTP_ATTEMPTS_EXHAUSTED", "Too many incorrect codes. Request a new one.")

    approval_hash = hash_otp_approval(phone, purpose, code)
    if challenge["approved_at"] is not None:
        if not hmac.compare_digest(str(challenge["approved_code_hash"]), approval_hash):
            db.execute(
                text(
                    """
                    update public.auth_otp_rate_limits
                    set attempts = attempts + 1
                    where phone = :phone and purpose = :purpose
                    """
                ),
                {"phone": phone, "purpose": purpose},
            )
            db.commit()
            logger.warning("Twilio Verify approved-code retry mismatch for %s flow.", purpose)
            raise APIError(400, "INVALID_OTP", "That verification code is incorrect.")
        logger.info("Retrying a database transaction after Twilio Verify approval for %s flow.", purpose)
        return

    approved = check_phone_verification(
        phone,
        code,
        str(challenge["verification_sid"]),
    )
    if not approved:
        db.execute(
            text(
                """
                update public.auth_otp_rate_limits
                set attempts = attempts + 1
                where phone = :phone and purpose = :purpose
                """
            ),
            {"phone": phone, "purpose": purpose},
        )
        db.commit()
        logger.warning("Twilio Verify rejected a code for %s flow.", purpose)
        raise APIError(400, "INVALID_OTP", "That verification code is incorrect.")
    db.execute(
        text(
            """
            update public.auth_otp_rate_limits
            set approved_at = now(), approved_code_hash = :approved_code_hash
            where phone = :phone and purpose = :purpose and verified_at is null
            """
        ),
        {"phone": phone, "purpose": purpose, "approved_code_hash": approval_hash},
    )
    db.commit()
    logger.info("Twilio Verify approved a code for %s flow.", purpose)


def _consume_verified_code(db: Session, phone: str, purpose: str, code: str) -> None:
    consumed = db.execute(
        text(
            """
            update public.auth_otp_rate_limits
            set verified_at = now()
            where phone = :phone and purpose = :purpose
              and approved_code_hash = :approved_code_hash
              and approved_at >= now() - (:lifetime_minutes * interval '1 minute')
              and verified_at is null
            returning phone
            """
        ),
        {
            "phone": phone,
            "purpose": purpose,
            "approved_code_hash": hash_otp_approval(phone, purpose, code),
            "lifetime_minutes": OTP_LIFETIME_MINUTES,
        },
    ).scalar_one_or_none()
    if consumed is None:
        raise APIError(400, "OTP_ALREADY_USED", "That verification code cannot be used again. Request a new one.")


def _start_response(phone: str) -> OtpStartResponse:
    return OtpStartResponse(masked_phone=mask_phone(phone), resend_after_seconds=OTP_COOLDOWN_SECONDS)


def start_patient_registration(
    payload: PhoneRequest,
    db: database_session,
) -> OtpStartResponse:
    existing = db.execute(
        text(
            """
            select exists (
                select 1 from public.profiles
                where phone = :phone
            ) or exists (
                select 1 from public.patients
                where phone = :phone and user_id is not null
            )
            """
        ),
        {"phone": payload.phone},
    ).scalar_one()
    if existing:
        raise APIError(409, "PHONE_ALREADY_REGISTERED", "This number already has an account. Sign in or reset its password.")
    try:
        _start_verification(db, payload.phone, "patient_registration")
    except APIError:
        raise
    logger.info("Patient registration verification sent through Twilio Verify.")
    return _start_response(payload.phone)


def verify_patient_registration(
    payload: PatientRegistrationVerifyRequest,
    db: database_session,
) -> AuthSessionResponse:
    _verify_code(db, payload.phone, "patient_registration", payload.code)
    now = datetime.now(INDIA_TIME)
    profile_id = uuid4()
    password_hash = hash_password(payload.password)
    try:
        patient = db.execute(
            text("select id, patient_code, user_id from public.patients where phone = :phone for update"),
            {"phone": payload.phone},
        ).mappings().one_or_none()
        if patient and patient["user_id"] is not None:
            raise APIError(409, "PHONE_ALREADY_REGISTERED", "This number already has an account. Sign in or reset its password.")

        duplicate_email = db.execute(
            text(
                """
                select exists (
                    select 1 from public.profiles where lower(email) = lower(:email)
                ) or exists (
                    select 1 from public.patients
                    where lower(email) = lower(:email) and phone <> :phone
                )
                """
            ),
            {"email": str(payload.email), "phone": payload.phone},
        ).scalar_one()
        if duplicate_email:
            raise APIError(409, "EMAIL_ALREADY_REGISTERED", "That email address is already associated with an account.")

        db.execute(
            text(
                """
                insert into public.profiles (id, role, full_name, phone, email)
                values (:id, 'patient', :full_name, :phone, :email)
                """
            ),
            {
                "id": profile_id,
                "full_name": payload.full_name,
                "phone": payload.phone,
                "email": str(payload.email),
            },
        )
        if patient:
            patient_result = db.execute(
                text(
                    """
                    update public.patients
                    set user_id = :user_id, full_name = :full_name, email = :email, dob = :dob,
                        gender = :gender, consent_ai = :consent_ai,
                        consent_calls = :consent_calls, consent_whatsapp = :consent_whatsapp
                    where id = :patient_id and user_id is null
                    returning id, patient_code
                    """
                ),
                {
                    "user_id": profile_id,
                    "full_name": payload.full_name,
                    "email": str(payload.email),
                    "dob": payload.dob,
                    "gender": payload.gender,
                    "consent_ai": payload.consent_ai,
                    "consent_calls": payload.consent_calls,
                    "consent_whatsapp": payload.consent_whatsapp,
                    "patient_id": patient["id"],
                },
            ).mappings().one_or_none()
        else:
            patient_code = next_patient_code(db, now.year)
            patient_result = db.execute(
                text(
                    """
                    insert into public.patients (
                        patient_code, user_id, full_name, phone, email, dob, gender,
                        consent_ai, consent_calls, consent_whatsapp
                    )
                    values (
                        :patient_code, :user_id, :full_name, :phone, :email, :dob, :gender,
                        :consent_ai, :consent_calls, :consent_whatsapp
                    )
                    returning id, patient_code
                    """
                ),
                {
                    "patient_code": patient_code,
                    "user_id": profile_id,
                    "full_name": payload.full_name,
                    "phone": payload.phone,
                    "email": str(payload.email),
                    "dob": payload.dob,
                    "gender": payload.gender,
                    "consent_ai": payload.consent_ai,
                    "consent_calls": payload.consent_calls,
                    "consent_whatsapp": payload.consent_whatsapp,
                },
            ).mappings().one()
        if patient_result is None:
            raise APIError(409, "REGISTRATION_CONFLICT", "This mobile number is already linked to an account.")
        db.execute(
            text(
                """
                insert into public.auth_credentials (profile_id, password_hash)
                values (:profile_id, :password_hash)
                """
            ),
            {"profile_id": profile_id, "password_hash": password_hash},
        )
        _consume_verified_code(db, payload.phone, "patient_registration", payload.code)
        profile = AuthProfile(
            id=profile_id,
            role="patient",
            full_name=payload.full_name,
            email=payload.email,
            is_active=True,
            patient_id=patient_result["id"],
            patient_code=patient_result["patient_code"],
        )
        session = _issue_session(db, profile)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        logger.warning("Patient registration conflicted with an existing database record.")
        raise APIError(409, "REGISTRATION_CONFLICT", "This mobile number or email is already in use.") from error
    except Exception:
        db.rollback()
        raise

    logger.info("Patient registration completed after Twilio Verify approval.")
    return session


def patient_login(payload: PatientLoginRequest, db: database_session) -> AuthSessionResponse:
    result = db.execute(
        text(
            """
            select p.id, p.role, p.full_name, p.email, p.is_active,
                   patient.id as patient_id, patient.patient_code, credentials.password_hash
            from public.patients as patient
            join public.profiles as p on p.id = patient.user_id
            join public.auth_credentials as credentials on credentials.profile_id = p.id
            where patient.phone = :phone and p.role = 'patient'
            """
        ),
        {"phone": payload.phone},
    ).mappings().one_or_none()
    if (
        result is None
        or not result["is_active"]
        or not isinstance(result["password_hash"], str)
        or not verify_password(payload.password, result["password_hash"])
    ):
        logger.warning("Patient password authentication rejected.")
        raise APIError(401, "INVALID_CREDENTIALS", "The sign-in details could not be verified.")
    profile = AuthProfile.model_validate(dict(result))
    try:
        session = _issue_session(db, profile)
        db.commit()
    except Exception:
        db.rollback()
        raise
    logger.info("Patient authenticated with phone and password.")
    return session


def start_staff_login(payload: StaffOtpRequest, db: database_session) -> OtpStartResponse:
    rows = db.execute(
        text(
            """
            select id
            from public.profiles
            where phone = :phone and role = :role and is_active
            limit 2
            """
        ),
        {"phone": payload.phone, "role": payload.role},
    ).mappings().all()
    if len(rows) == 1:
        try:
            _start_verification(db, payload.phone, "staff_login")
        except APIError as error:
            if error.detail.get("code") != "OTP_RESEND_TOO_SOON":
                raise
            return _start_response(payload.phone)
    return _start_response(payload.phone)


def verify_staff_login(payload: StaffOtpVerifyRequest, db: database_session) -> AuthSessionResponse:
    try:
        _verify_code(db, payload.phone, "staff_login", payload.code)
    except APIError as error:
        if error.detail.get("code") in {
            "OTP_CHALLENGE_NOT_FOUND",
            "OTP_EXPIRED",
            "INVALID_OTP",
            "OTP_ALREADY_USED",
            "OTP_ATTEMPTS_EXHAUSTED",
        }:
            raise APIError(401, "INVALID_STAFF_LOGIN", "The sign-in details could not be verified.") from error
        raise
    rows = db.execute(
        text(f"{PROFILE_SELECT} where p.phone = :phone and p.role = :role and p.is_active limit 2"),
        {"phone": payload.phone, "role": payload.role},
    ).mappings().all()
    if len(rows) != 1:
        db.rollback()
        raise APIError(401, "INVALID_STAFF_LOGIN", "The sign-in details could not be verified.")
    profile = AuthProfile.model_validate(dict(rows[0]))
    try:
        _consume_verified_code(db, payload.phone, "staff_login", payload.code)
        session = _issue_session(db, profile)
        db.commit()
    except Exception:
        db.rollback()
        raise
    logger.info("Staff authenticated through Twilio Verify OTP.")
    return session


def start_password_reset(payload: PhoneRequest, db: database_session) -> OtpStartResponse:
    exists = db.execute(
        text(
            """
            select exists (
                select 1 from public.patients as patient
                join public.profiles as profile on profile.id = patient.user_id
                where patient.phone = :phone and profile.role = 'patient' and profile.is_active
            )
            """
        ),
        {"phone": payload.phone},
    ).scalar_one()
    if exists:
        try:
            _start_verification(db, payload.phone, "password_reset")
        except APIError as error:
            if error.detail.get("code") != "OTP_RESEND_TOO_SOON":
                raise
    return _start_response(payload.phone)


def reset_patient_password(payload: PasswordResetRequest, db: database_session) -> AuthSessionResponse:
    _verify_code(db, payload.phone, "password_reset", payload.code)
    result = db.execute(
        text(
            """
            select profile.id, profile.role, profile.full_name, profile.email, profile.is_active,
                   patient.id as patient_id, patient.patient_code
            from public.patients as patient
            join public.profiles as profile on profile.id = patient.user_id
            where patient.phone = :phone and profile.role = 'patient' and profile.is_active
            """
        ),
        {"phone": payload.phone},
    ).mappings().one_or_none()
    if result is None:
        db.rollback()
        raise APIError(400, "PASSWORD_RESET_UNAVAILABLE", "Password reset could not be completed.")
    profile = AuthProfile.model_validate(dict(result))
    try:
        db.execute(
            text(
                """
                insert into public.auth_credentials (profile_id, password_hash)
                values (:profile_id, :password_hash)
                on conflict (profile_id) do update
                set password_hash = excluded.password_hash, updated_at = now()
                """
            ),
            {"profile_id": profile.id, "password_hash": hash_password(payload.password)},
        )
        _consume_verified_code(db, payload.phone, "password_reset", payload.code)
        db.execute(
            text(
                """
                update public.auth_refresh_tokens
                set revoked_at = now()
                where profile_id = :profile_id and revoked_at is null
                """
            ),
            {"profile_id": profile.id},
        )
        session = _issue_session(db, profile)
        db.commit()
    except Exception:
        db.rollback()
        raise
    logger.info("Patient password reset after Twilio Verify approval.")
    return session


def refresh_session(payload: RefreshSessionRequest, db: database_session) -> AuthSessionResponse:
    result = db.execute(
        text(
            """
            select id, profile_id, expires_at
            from public.auth_refresh_tokens
            where token_hash = :token_hash and revoked_at is null
            for update
            """
        ),
        {"token_hash": hash_refresh_token(payload.refresh_token)},
    ).mappings().one_or_none()
    if result is None or result["expires_at"] <= datetime.now(timezone.utc):
        db.rollback()
        raise APIError(401, "INVALID_REFRESH_TOKEN", "Your sign-in session has expired. Sign in again.")
    profile = _active_profile(_profile_row(db, result["profile_id"]))
    try:
        db.execute(
            text("update public.auth_refresh_tokens set revoked_at = now(), last_used_at = now() where id = :id"),
            {"id": result["id"]},
        )
        session = _issue_session(db, profile)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return session


def logout(payload: RefreshSessionRequest, db: database_session) -> Response:
    db.execute(
        text(
            """
            update public.auth_refresh_tokens
            set revoked_at = now(), last_used_at = now()
            where token_hash = :token_hash and revoked_at is null
            """
        ),
        {"token_hash": hash_refresh_token(payload.refresh_token)},
    )
    db.commit()
    return Response(status_code=204)


@router.post("/auth/patient/register/start", response_model=OtpStartResponse)
def patient_registration_start(payload: PhoneRequest, db: database_session) -> OtpStartResponse:
    return start_patient_registration(payload, db)


@router.post("/auth/patient/register/verify", response_model=AuthSessionResponse)
def patient_registration_verify(payload: PatientRegistrationVerifyRequest, db: database_session) -> AuthSessionResponse:
    return verify_patient_registration(payload, db)


@router.post("/auth/patient/login", response_model=AuthSessionResponse)
def patient_password_login(payload: PatientLoginRequest, db: database_session) -> AuthSessionResponse:
    return patient_login(payload, db)


@router.post("/auth/staff/otp/start", response_model=OtpStartResponse)
def staff_otp_start(payload: StaffOtpRequest, db: database_session) -> OtpStartResponse:
    return start_staff_login(payload, db)


@router.post("/auth/staff/otp/verify", response_model=AuthSessionResponse)
def staff_otp_verify(payload: StaffOtpVerifyRequest, db: database_session) -> AuthSessionResponse:
    return verify_staff_login(payload, db)


@router.post("/auth/password-reset/start", response_model=OtpStartResponse)
def password_reset_start(payload: PhoneRequest, db: database_session) -> OtpStartResponse:
    return start_password_reset(payload, db)


@router.post("/auth/password-reset/verify", response_model=AuthSessionResponse)
def password_reset_verify(payload: PasswordResetRequest, db: database_session) -> AuthSessionResponse:
    return reset_patient_password(payload, db)


@router.post("/auth/refresh", response_model=AuthSessionResponse)
def auth_refresh(payload: RefreshSessionRequest, db: database_session) -> AuthSessionResponse:
    return refresh_session(payload, db)


@router.post("/auth/logout", status_code=204)
def auth_logout(
    payload: RefreshSessionRequest,
    db: database_session,
) -> Response:
    return logout(payload, db)


@router.get("/auth/me", response_model=AuthMeResponse)
def auth_me(profile: AuthProfile = Depends(get_current_profile)) -> AuthMeResponse:
    return _profile_response(profile)
