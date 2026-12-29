from datetime import date, datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


VisitStatus = Literal[
    "waiting",
    "with_doctor",
    "lab_pending",
    "pharmacy_pending",
    "ready_for_billing",
    "paid",
    "cancelled",
]


class VisitCheckInRequest(BaseModel):
    appointment_id: UUID | None = None
    patient_id: UUID | None = None
    doctor_id: UUID | None = None

    @model_validator(mode="after")
    def require_appointment_or_walk_in_details(self) -> "VisitCheckInRequest":
        if self.appointment_id is None and (self.patient_id is None or self.doctor_id is None):
            raise ValueError("Provide an appointment or both a patient and doctor for walk-in check-in.")
        return self


class VisitCheckInResponse(BaseModel):
    id: UUID
    visit_code: str
    patient_id: UUID
    patient_code: str
    patient_name: str
    doctor_id: UUID
    doctor_name: str
    appointment_id: UUID | None
    token_no: int
    visit_date: date
    status: VisitStatus


class QueueEntry(BaseModel):
    id: UUID
    visit_code: str
    token_no: int
    visit_date: date
    patient_id: UUID
    patient_code: str
    patient_name: str
    doctor_id: UUID
    doctor_name: str
    appointment_id: UUID | None
    appointment_time: datetime | None
    status: VisitStatus
    created_at: datetime


class ReceptionDashboard(BaseModel):
    date: date
    appointments: int
    checked_in: int
    waiting: int
    pending_bills: int


class DoctorScheduleSetting(BaseModel):
    id: UUID
    weekday: int
    start_time: time
    end_time: time
    slot_minutes: int
    max_patients_per_slot: int = 1


class DoctorClinicSetting(BaseModel):
    id: UUID
    full_name: str
    speciality: str
    consultation_fee_paise: int
    schedules: list[DoctorScheduleSetting]


class LabTestClinicSetting(BaseModel):
    id: UUID
    name: str
    code: str
    price_paise: int
    is_active: bool


class ClinicSettings(BaseModel):
    doctors: list[DoctorClinicSetting]
    lab_tests: list[LabTestClinicSetting]


class DoctorFeeUpdate(BaseModel):
    consultation_fee_paise: int = Field(ge=0)


class DoctorScheduleUpdate(BaseModel):
    doctor_id: UUID
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    slot_minutes: int = Field(ge=5, le=240)
    max_patients_per_slot: int = Field(ge=1, le=2_147_483_647)

    @model_validator(mode="after")
    def require_valid_time_range(self) -> "DoctorScheduleUpdate":
        if self.end_time <= self.start_time:
            raise ValueError("Schedule end time must be after its start time.")
        return self


class LabTestPriceUpdate(BaseModel):
    price_paise: int = Field(ge=0)


class SettingsSaved(BaseModel):
    saved: bool = True
