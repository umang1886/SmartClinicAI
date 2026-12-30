import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.auth import PatientGender


class DoctorOption(BaseModel):
    id: UUID
    full_name: str
    speciality: str
    consultation_fee_paise: int


class AppointmentSlot(BaseModel):
    starts_at: datetime
    label: str
    booked_count: int
    capacity: int
    is_available: bool


class AppointmentSlotSuggestion(AppointmentSlot):
    slot_date: date


class AppointmentCreate(BaseModel):
    doctor_id: UUID
    starts_at: datetime
    reason: str = Field(default="", max_length=500)

    @field_validator("starts_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        return value

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        return value.strip()


class PatientAppointment(BaseModel):
    id: UUID
    doctor_id: UUID
    doctor_name: str
    speciality: str
    starts_at: datetime
    reason: str
    status: Literal["confirmed", "checked_in", "completed", "cancelled", "no_show"]


class PatientProfile(BaseModel):
    id: UUID
    patient_code: str
    full_name: str
    phone: str
    email: EmailStr | None
    dob: date | None
    gender: PatientGender | None
    allergies: str
    conditions: str
    consent_ai: bool
    consent_calls: bool
    consent_whatsapp: bool


class PatientProfileUpdate(BaseModel):
    full_name: str = Field(min_length=1, max_length=160)
    email: EmailStr
    dob: date
    gender: PatientGender

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Full name is required.")
        return value


class ReceptionPatientCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=160)
    phone: str = Field(min_length=9, max_length=16)
    email: EmailStr | None = None
    dob: date | None = None
    gender: PatientGender = "prefer_not_to_say"
    consent_whatsapp: bool = False

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Full name is required.")
        return value

    @field_validator("phone")
    @classmethod
    def require_international_phone(cls, value: str) -> str:
        phone = value.strip()
        if not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
            raise ValueError("Enter the mobile number in international format, including + and country code.")
        return phone


class ReceptionPatient(BaseModel):
    id: UUID
    patient_code: str
    full_name: str
    phone: str
    email: EmailStr | None
    dob: date | None


class ReceptionAppointmentCreate(BaseModel):
    patient_id: UUID
    doctor_id: UUID
    starts_at: datetime
    reason: str = Field(default="", max_length=500)

    @field_validator("starts_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        return value

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        return value.strip()


class AppointmentReschedule(BaseModel):
    doctor_id: UUID
    starts_at: datetime

    @field_validator("starts_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        return value


class AppointmentCancel(BaseModel):
    reason: str = Field(default="Cancelled by clinic.", max_length=300)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        return value.strip() or "Cancelled by clinic."


class ReceptionAppointment(BaseModel):
    id: UUID
    patient_id: UUID
    patient_code: str
    patient_name: str
    patient_phone: str
    doctor_id: UUID
    doctor_name: str
    speciality: str
    starts_at: datetime
    reason: str
    status: Literal["confirmed", "checked_in", "completed", "cancelled", "no_show"]
    cancellation_reason: str | None
