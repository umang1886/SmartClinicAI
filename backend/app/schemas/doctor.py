from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class DoctorQueueAppointment(BaseModel):
    id: UUID
    patient_code: str
    patient_name: str
    starts_at: datetime
    reason: str
    status: str
    appointment_status: Literal["confirmed", "cancelled", "rescheduled"] | None
    visit_status: Literal["awaiting_check_in"] | None


class DoctorQueueVisit(BaseModel):
    id: UUID
    visit_code: str
    token_no: int
    patient_code: str
    patient_name: str
    allergies: str
    conditions: str
    appointment_time: datetime | None
    status: str
    visit_status: Literal["waiting", "in_progress", "completed"]


class DoctorQueueResponse(BaseModel):
    date: date
    appointments: list[DoctorQueueAppointment]
    visits: list[DoctorQueueVisit]
    completed_visits: list[DoctorQueueVisit] = Field(default_factory=list)


class DoctorPatientSummary(BaseModel):
    id: UUID
    patient_code: str
    full_name: str
    dob: date | None
    gender: str | None
    allergies: str
    conditions: str


class DoctorHistoryVisit(BaseModel):
    id: UUID
    visit_code: str
    visit_date: date
    token_no: int
    status: str
    follow_up_date: date | None
    diagnosis: str
    prescriptions: list[str]


class DoctorConsultation(BaseModel):
    symptoms: str
    observations: str
    assessment: str
    diagnosis: str
    notes: str
    completed_at: datetime | None


class DoctorPrescriptionItem(BaseModel):
    id: UUID
    medicine_id: UUID
    medicine_name: str
    dosage: str
    frequency: str
    duration: str
    quantity: int
    instructions: str
    status: str


class DoctorLabOrder(BaseModel):
    id: UUID
    lab_test_id: UUID
    name: str
    code: str
    price_paise: int
    status: str


class DoctorVisitWorkspace(BaseModel):
    id: UUID
    visit_code: str
    status: str
    follow_up_date: date | None
    is_locked: bool
    consultation: DoctorConsultation | None
    prescription_items: list[DoctorPrescriptionItem]
    lab_orders: list[DoctorLabOrder]


class DoctorReportSummary(BaseModel):
    report_id: UUID
    visit_code: str
    uploaded_at: datetime
    test_names: list[str]


class DoctorPatientRecord(BaseModel):
    patient: DoctorPatientSummary
    history: list[DoctorHistoryVisit]
    reports: list[DoctorReportSummary]
    visit: DoctorVisitWorkspace | None


class DoctorCatalogMedicine(BaseModel):
    id: UUID
    name: str
    manufacturer: str
    unit: str


class DoctorCatalogLabTest(BaseModel):
    id: UUID
    name: str
    code: str
    price_paise: int


class DoctorCatalog(BaseModel):
    medicines: list[DoctorCatalogMedicine]
    lab_tests: list[DoctorCatalogLabTest]


class ConsultationUpdate(BaseModel):
    symptoms: str = Field(default="", max_length=4000)
    observations: str = Field(default="", max_length=4000)
    assessment: str = Field(default="", max_length=4000)
    diagnosis: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=8000)
    follow_up_date: date | None = None

    @field_validator("symptoms", "observations", "assessment", "diagnosis", "notes")
    @classmethod
    def trim_text(cls, value: str) -> str:
        return value.strip()


class PrescriptionItemInput(BaseModel):
    medicine_id: UUID
    dosage: str = Field(min_length=1, max_length=120)
    frequency: str = Field(min_length=1, max_length=120)
    duration: str = Field(min_length=1, max_length=120)
    quantity: int = Field(gt=0, le=10000)
    instructions: str = Field(default="", max_length=1000)

    @field_validator("dosage", "frequency", "duration")
    @classmethod
    def require_nonempty_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This prescription field is required.")
        return value

    @field_validator("instructions")
    @classmethod
    def trim_instructions(cls, value: str) -> str:
        return value.strip()


class PrescriptionUpdate(BaseModel):
    items: list[PrescriptionItemInput] = Field(max_length=50)

    @field_validator("items")
    @classmethod
    def require_unique_medicines(cls, value: list[PrescriptionItemInput]) -> list[PrescriptionItemInput]:
        medicine_ids = [item.medicine_id for item in value]
        if len(set(medicine_ids)) != len(medicine_ids):
            raise ValueError("A medicine can only appear once in a prescription update.")
        return value


class LabOrdersCreate(BaseModel):
    test_ids: list[UUID] = Field(min_length=1, max_length=30)

    @field_validator("test_ids")
    @classmethod
    def require_unique_tests(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("A lab test can only be ordered once per visit.")
        return value


class VisitComplete(BaseModel):
    follow_up_date: date | None = None
