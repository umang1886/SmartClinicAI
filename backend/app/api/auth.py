import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.core.ids import next_patient_code
from app.core.security import (
    get_current_profile,
    get_supabase_user,
    profile_from_row,
    staff_role_matches,
)
from app.schemas.auth import (
    AuthMeResponse,
    AuthProfile,
    RegistrationCompletionRequest,
    RegistrationCompletionResponse,
    StaffLoginRequest,
    StaffLoginResponse,
    SupabaseAuthUser,
)

router = APIRouter(tags=["auth"])
WRONG_STAFF_CREDENTIALS = "Incorrect email, password or role."
INDIA_TIME = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)


def _auth_headers(anon_key: str) -> dict[str, str]:
    return {"apikey": anon_key, "Content-Type": "application/json"}


def _staff_password_sign_in(email: str, password: str) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication is not configured.")
    try:
        response = httpx.post(
            f"{settings.supabase_url}/auth/v1/token?grant_type=password",
            headers=_auth_headers(settings.supabase_anon_key),
            json={"email": email, "password": password},
            timeout=10,
        )
    except httpx.RequestError as error:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication service is unavailable.") from error
    if response.status_code in {400, 401, 403}:
        return None
    if response.status_code == 429:
        raise APIError(429, "RATE_LIMITED", "Too many authentication attempts. Try again shortly.")
    if response.status_code >= 500 or response.status_code == 404:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication service is unavailable.")
    if response.status_code >= 400:
        return None
    try:
        payload = response.json()
    except ValueError as error:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication service returned an invalid response.") from error
    return payload if isinstance(payload, dict) else None


def _profile_response(profile: AuthProfile) -> AuthMeResponse:
    return AuthMeResponse(
        id=profile.id,
        role=profile.role,
        full_name=profile.full_name,
        email=profile.email,
        patient_id=profile.patient_id,
        patient_code=profile.patient_code,
    )


@router.post("/auth/complete-registration", response_model=RegistrationCompletionResponse)
def complete_registration(
    payload: RegistrationCompletionRequest,
    user: SupabaseAuthUser = Depends(get_supabase_user),
    db: Session = Depends(get_db),
) -> RegistrationCompletionResponse:
    if not user.phone or not user.phone_confirmed_at:
        logger.warning("Patient registration completion denied: Supabase phone is not confirmed.")
        raise APIError(403, "PHONE_UNVERIFIED", "Verify your mobile number before completing registration.")

    now = datetime.now(INDIA_TIME)
    year = now.year
    try:
        with db.begin():
            existing_profile = db.execute(
                text("select role, is_active from public.profiles where id = :id for update"),
                {"id": user.id},
            ).mappings().one_or_none()
            if existing_profile and existing_profile["role"] != "patient":
                raise APIError(403, "ROLE_MISMATCH", "This account cannot be registered as a patient.")
            if existing_profile and not existing_profile["is_active"]:
                raise APIError(403, "ACCOUNT_INACTIVE", "This account is inactive.")

            linked_patient = db.execute(
                text(
                    """
                    select id, patient_code, phone
                    from public.patients
                    where user_id = :user_id
                    for update
                    """
                ),
                {"user_id": user.id},
            ).mappings().one_or_none()
            if linked_patient and linked_patient["phone"] != user.phone:
                raise APIError(409, "PHONE_MISMATCH", "This account is already linked to a different mobile number.")

            walk_in = db.execute(
                text(
                    """
                    select id, patient_code, user_id
                    from public.patients
                    where phone = :phone
                    for update
                    """
                ),
                {"phone": user.phone},
            ).mappings().one_or_none()
            if walk_in and walk_in["user_id"] not in (None, user.id):
                raise APIError(409, "PHONE_ALREADY_LINKED", "This mobile number is already linked to another account.")

            profile_result = db.execute(
                text(
                    """
                    insert into public.profiles (id, role, full_name, phone, email)
                    values (:id, 'patient', :full_name, :phone, :email)
                    on conflict (id) do update
                    set full_name = excluded.full_name,
                        phone = excluded.phone,
                        email = excluded.email
                    where public.profiles.role = 'patient'
                    returning id
                    """
                ),
                {
                    "id": user.id,
                    "full_name": payload.full_name,
                    "phone": user.phone,
                    "email": str(payload.email),
                },
            ).scalar_one_or_none()
            if profile_result is None:
                raise APIError(403, "ROLE_MISMATCH", "This account cannot be registered as a patient.")
            patient = linked_patient or walk_in
            if patient:
                patient_result = db.execute(
                    text(
                        """
                        update public.patients
                        set user_id = :user_id,
                            full_name = :full_name,
                            email = :email,
                            dob = :dob,
                            gender = :gender,
                            consent_ai = :consent_ai,
                            consent_calls = :consent_calls,
                            consent_whatsapp = :consent_whatsapp
                        where id = :patient_id
                          and (user_id is null or user_id = :user_id)
                        returning id, patient_code
                        """
                    ),
                    {
                        "user_id": user.id,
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
                code = next_patient_code(db, year)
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
                        on conflict (phone) do update
                        set user_id = excluded.user_id,
                            full_name = excluded.full_name,
                            email = excluded.email,
                            dob = excluded.dob,
                            gender = excluded.gender,
                            consent_ai = excluded.consent_ai,
                            consent_calls = excluded.consent_calls,
                            consent_whatsapp = excluded.consent_whatsapp
                        where public.patients.user_id is null
                           or public.patients.user_id = excluded.user_id
                        returning id, patient_code
                        """
                    ),
                    {
                        "patient_code": code,
                        "user_id": user.id,
                        "full_name": payload.full_name,
                        "phone": user.phone,
                        "email": str(payload.email),
                        "dob": payload.dob,
                        "gender": payload.gender,
                        "consent_ai": payload.consent_ai,
                        "consent_calls": payload.consent_calls,
                        "consent_whatsapp": payload.consent_whatsapp,
                    },
                ).mappings().one_or_none()

            if patient_result is None:
                raise APIError(409, "REGISTRATION_CONFLICT", "This mobile number is already linked to another account.")
            profile = AuthProfile(
                id=user.id,
                role="patient",
                full_name=payload.full_name,
                email=payload.email,
                is_active=True,
                patient_id=patient_result["id"],
                patient_code=patient_result["patient_code"],
            )
    except IntegrityError as error:
        logger.warning("Patient registration completion failed due to a database integrity conflict.")
        raise APIError(409, "REGISTRATION_CONFLICT", "This mobile number is already linked to another account.") from error

    logger.info("Patient registration completed after Supabase phone verification.")
    return RegistrationCompletionResponse(
        profile=_profile_response(profile),
        patient_code=profile.patient_code or "",
    )


@router.post("/auth/staff-login", response_model=StaffLoginResponse)
def staff_login(payload: StaffLoginRequest, db: Session = Depends(get_db)) -> StaffLoginResponse:
    session = _staff_password_sign_in(str(payload.email), payload.password)
    if not session:
        raise APIError(401, "INVALID_STAFF_LOGIN", WRONG_STAFF_CREDENTIALS)
    user = session.get("user")
    if not isinstance(user, dict) or not user.get("id"):
        raise APIError(401, "INVALID_STAFF_LOGIN", WRONG_STAFF_CREDENTIALS)

    result = db.execute(
        text("select id, role, full_name, email, is_active from public.profiles where id = :id"),
        {"id": user["id"]},
    ).mappings().one_or_none()
    profile = profile_from_row(dict(result)) if result else None
    if not staff_role_matches(profile, payload.role):
        raise APIError(401, "INVALID_STAFF_LOGIN", WRONG_STAFF_CREDENTIALS)

    access_token = session.get("access_token")
    refresh_token = session.get("refresh_token")
    if not isinstance(access_token, str) or not isinstance(refresh_token, str):
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication service returned an invalid session.")
    return StaffLoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int(session.get("expires_in", 3600)),
        token_type=str(session.get("token_type", "bearer")),
    )


@router.get("/auth/me", response_model=AuthMeResponse)
def auth_me(profile: AuthProfile = Depends(get_current_profile)) -> AuthMeResponse:
    return _profile_response(profile)

