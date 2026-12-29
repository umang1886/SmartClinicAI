from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.services.auth_tokens import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


def get_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise APIError(401, "MISSING_BEARER_TOKEN", "Sign in to continue.")
    return credentials.credentials


def get_current_profile(
    access_token: Annotated[str, Depends(get_bearer_token)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthProfile:
    profile_id = decode_access_token(access_token)
    result = db.execute(
        text(
            """
            select p.id, p.role, p.full_name, p.email, p.is_active,
                   patient.id as patient_id, patient.patient_code
            from public.profiles as p
            left join public.patients as patient on patient.user_id = p.id
            where p.id = :profile_id
            """
        ),
        {"profile_id": profile_id},
    ).mappings().one_or_none()
    if result is None:
        raise APIError(401, "ACCOUNT_NOT_FOUND", "This account is no longer available.")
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
