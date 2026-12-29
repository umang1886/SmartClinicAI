import base64
import binascii
import json
import time
from collections.abc import Callable
from typing import Annotated

import httpx
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.schemas.auth import AuthProfile, SupabaseAuthUser

bearer_scheme = HTTPBearer(auto_error=False)


def _session_rejection_code(
    response: httpx.Response,
    access_token: str,
    expected_issuer: str,
) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        message = str(payload.get("message", "")).casefold()
        if "api key" in message or "apikey" in message:
            return "SUPABASE_API_KEY_REJECTED"

    try:
        token_payload = access_token.split(".")[1]
        decoded = base64.urlsafe_b64decode(token_payload + "=" * (-len(token_payload) % 4))
        claims = json.loads(decoded)
    except (IndexError, ValueError, UnicodeDecodeError, binascii.Error):
        claims = None
    # Unverified claims are used only to classify the error; Supabase Auth validates the token.
    if isinstance(claims, dict):
        issuer = claims.get("iss")
        if isinstance(issuer, str) and issuer.rstrip("/") != expected_issuer.rstrip("/"):
            return "TOKEN_PROJECT_MISMATCH"
        expires_at = claims.get("exp")
        if isinstance(expires_at, (int, float)) and expires_at <= time.time():
            return "SUPABASE_TOKEN_EXPIRED"
    return "INVALID_SUPABASE_SESSION"


def get_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise APIError(401, "MISSING_BEARER_TOKEN", "Sign in to continue.")
    return credentials.credentials


def get_supabase_user(
    access_token: Annotated[str, Depends(get_bearer_token)],
) -> SupabaseAuthUser:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication is not configured.")
    try:
        response = httpx.get(
            f"{settings.supabase_url}/auth/v1/user",
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {access_token}",
            },
            timeout=10,
        )
    except httpx.RequestError as error:
        raise APIError(503, "AUTH_UNAVAILABLE", "Could not verify the sign-in session.") from error
    if response.status_code in {401, 403}:
        raise APIError(
            401,
            _session_rejection_code(
                response,
                access_token,
                f"{settings.supabase_url}/auth/v1",
            ),
            "Sign in to continue.",
        )
    if response.status_code == 429:
        raise APIError(429, "RATE_LIMITED", "Too many authentication attempts. Try again shortly.")
    if response.status_code >= 500 or response.status_code == 404:
        raise APIError(503, "AUTH_UNAVAILABLE", "Authentication service is unavailable.")
    if response.status_code >= 400:
        raise APIError(401, "SUPABASE_SESSION_REJECTED", "Sign in to continue.")
    try:
        return SupabaseAuthUser.model_validate(response.json())
    except (ValueError, TypeError) as error:
        raise APIError(401, "INVALID_SUPABASE_USER_RESPONSE", "Sign in to continue.") from error


def get_current_profile(
    user: Annotated[SupabaseAuthUser, Depends(get_supabase_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthProfile:
    result = db.execute(
        text(
            """
            select p.id, p.role, p.full_name, p.email, p.is_active,
                   patient.id as patient_id, patient.patient_code
            from public.profiles as p
            left join public.patients as patient on patient.user_id = p.id
            where p.id = :user_id
            """
        ),
        {"user_id": user.id},
    ).mappings().one_or_none()
    if result is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    profile = AuthProfile.model_validate(dict(result))
    if not profile.is_active:
        raise APIError(403, "ACCOUNT_INACTIVE", "This account is inactive.")
    return profile


def enforce_role(profile: AuthProfile, allowed_roles: set[str]) -> AuthProfile:
    if profile.role not in allowed_roles:
        raise APIError(403, "FORBIDDEN", "You do not have permission to access this resource.")
    return profile


def require_role(*allowed_roles: str) -> Callable[..., AuthProfile]:
    allowed = set(allowed_roles)

    def dependency(
        profile: Annotated[AuthProfile, Depends(get_current_profile)],
    ) -> AuthProfile:
        return enforce_role(profile, allowed)

    return dependency


def staff_role_matches(profile: AuthProfile | None, selected_role: str) -> bool:
    return (
        profile is not None
        and profile.is_active
        and profile.role != "patient"
        and profile.role == selected_role
    )


def profile_from_row(row: dict[str, object]) -> AuthProfile:
    try:
        return AuthProfile.model_validate(row)
    except (ValueError, TypeError) as error:
        raise APIError(503, "PROFILE_INVALID", "The account profile is not configured correctly.") from error
