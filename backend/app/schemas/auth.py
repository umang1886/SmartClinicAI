import re
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

StaffRole = Literal["receptionist", "doctor", "lab_staff", "pharmacist"]
PatientGender = Literal["female", "male", "non_binary", "prefer_not_to_say", "unspecified"]


class RegistrationCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full_name: str = Field(min_length=1, max_length=160)
    email: EmailStr
    dob: date
    gender: PatientGender
    consent_ai: bool = False
    consent_calls: bool = False
    consent_whatsapp: bool = False

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Full name is required.")
        return value


class StaffLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: StaffRole
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class StaffLoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str


class AuthMeResponse(BaseModel):
    id: UUID
    role: Literal["patient", "receptionist", "doctor", "lab_staff", "pharmacist"]
    full_name: str
    email: EmailStr | None
    patient_id: UUID | None = None
    patient_code: str | None = None


class RegistrationCompletionResponse(BaseModel):
    profile: AuthMeResponse
    patient_code: str


class SupabaseAuthUser(BaseModel):
    id: UUID
    phone: str | None = None
    phone_confirmed_at: str | None = None

    @field_validator("phone")
    @classmethod
    def normalize_verified_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        phone = value.strip()
        if not phone:
            return None
        if re.fullmatch(r"[1-9]\d{7,14}", phone):
            return f"+{phone}"
        if re.fullmatch(r"\+[1-9]\d{7,14}", phone):
            return phone
        raise ValueError("The verified phone number must use international format.")


class AuthProfile(BaseModel):
    id: UUID
    role: Literal["patient", "receptionist", "doctor", "lab_staff", "pharmacist"]
    full_name: str
    email: EmailStr | None
    is_active: bool
    patient_id: UUID | None = None
    patient_code: str | None = None
