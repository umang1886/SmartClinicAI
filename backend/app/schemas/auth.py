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


class PhoneRequest(BaseModel):
    phone: str = Field(pattern=r"^\+[1-9]\d{7,14}$")


class PatientRegistrationVerifyRequest(RegistrationCompletionRequest):
    phone: str = Field(pattern=r"^\+[1-9]\d{7,14}$")
    code: str = Field(pattern=r"^\d{4,10}$")
    password: str = Field(min_length=8, max_length=256)


class PatientLoginRequest(PhoneRequest):
    password: str = Field(min_length=1, max_length=256)


class StaffOtpRequest(PhoneRequest):
    role: StaffRole


class StaffOtpVerifyRequest(StaffOtpRequest):
    code: str = Field(pattern=r"^\d{4,10}$")


class PasswordResetRequest(PhoneRequest):
    code: str = Field(pattern=r"^\d{4,10}$")
    password: str = Field(min_length=8, max_length=256)


class RefreshSessionRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=256)


class AuthMeResponse(BaseModel):
    id: UUID
    role: Literal["patient", "receptionist", "doctor", "lab_staff", "pharmacist"]
    full_name: str
    email: EmailStr | None
    patient_id: UUID | None = None
    patient_code: str | None = None


class OtpStartResponse(BaseModel):
    masked_phone: str
    resend_after_seconds: int


class AuthSessionResponse(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str
    profile: AuthMeResponse


class AuthProfile(BaseModel):
    id: UUID
    role: Literal["patient", "receptionist", "doctor", "lab_staff", "pharmacist"]
    full_name: str
    email: EmailStr | None
    is_active: bool
    patient_id: UUID | None = None
    patient_code: str | None = None
