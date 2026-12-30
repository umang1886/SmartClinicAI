from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


VisitPurpose = Literal["lab", "pharmacy"]
LabOrderStatus = Literal["ordered", "sample_collected", "in_progress", "completed", "declined"]
LabWorklistSection = Literal[
    "ordered",
    "sample_collected",
    "in_progress",
    "reports_to_upload",
    "completed_today",
]
LabWorklistStatus = Literal["ordered", "sample_collected", "in_progress", "completed", "uploaded"]


class VerificationRequest(BaseModel):
    patient_code: str = Field(pattern=r"^SC-\d{4}-\d{5}$")
    purpose: VisitPurpose = "lab"

    @field_validator("patient_code", mode="before")
    @classmethod
    def normalize_patient_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class VerificationConfirm(BaseModel):
    patient_code: str = Field(pattern=r"^SC-\d{4}-\d{5}$")
    purpose: VisitPurpose = "lab"
    code: str = Field(pattern=r"^\d{6}$")

    @field_validator("patient_code", mode="before")
    @classmethod
    def normalize_patient_code(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class VerificationChallengeResponse(BaseModel):
    masked_phone: str
    delivery_channel: Literal["sms", "whatsapp", "terminal", "patient_portal"]
    expires_in_seconds: int
    resend_after_seconds: int


class PatientVisitVerificationCode(BaseModel):
    id: UUID
    purpose: VisitPurpose
    code: str = Field(pattern=r"^\d{6}$")
    expires_at: datetime


class VerifiedOrderItem(BaseModel):
    id: UUID
    name: str
    code: str
    price_paise: int
    status: LabOrderStatus
    status_reason: str | None


class VerificationGrantResponse(BaseModel):
    grant_id: UUID
    visit_id: UUID
    visit_code: str
    patient_code: str
    patient_name: str
    expires_at: datetime
    orders: list[VerifiedOrderItem]


class LabDashboard(BaseModel):
    new_orders: int
    pending_samples: int
    in_progress: int
    reports_awaiting_upload: int
    completed_today: int


class LabWorklistItem(BaseModel):
    id: UUID
    visit_id: UUID
    report_id: UUID | None = None
    patient_name: str
    patient_code: str
    visit_code: str
    test_names: list[str]
    occurred_at: datetime
    status: LabWorklistStatus


class LabReportSummary(BaseModel):
    id: UUID
    patient_name: str
    patient_code: str
    visit_code: str
    uploaded_at: datetime
    test_names: list[str]
    status: Literal["uploaded"] = "uploaded"


class LabVisitResponse(BaseModel):
    id: UUID
    visit_code: str
    visit_date: date
    visit_status: str
    patient_code: str
    patient_name: str
    orders: list[VerifiedOrderItem]
    reports: list[LabReportSummary]


class LabOrderStatusUpdate(BaseModel):
    status: LabOrderStatus
    status_reason: str | None = Field(default=None, max_length=500)

    @field_validator("status_reason")
    @classmethod
    def trim_status_reason(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def require_decline_reason(self) -> "LabOrderStatusUpdate":
        if self.status == "declined" and not self.status_reason:
            raise ValueError("A reason is required when declining a lab order.")
        if self.status != "declined" and self.status_reason:
            raise ValueError("A status reason is only allowed when declining a lab order.")
        return self


class PatientReport(BaseModel):
    id: UUID
    visit_code: str
    uploaded_at: datetime
    test_names: list[str]
    ai_summary: str | None


class SignedReportURL(BaseModel):
    url: str
    expires_in_seconds: int


class ReportUploadResponse(BaseModel):
    report_id: UUID
    visit_code: str
    notification_status: Literal["queued", "skipped"]
    message: str
