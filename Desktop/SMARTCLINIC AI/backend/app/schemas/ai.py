from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ModelLabTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=120)
    unit: str | None = Field(default=None, max_length=40)
    ref_low: float | None = Field(default=None, allow_inf_nan=False)
    ref_high: float | None = Field(default=None, allow_inf_nan=False)
    ref_text: str | None = Field(default=None, max_length=160)


class ModelReportExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tests: list[ModelLabTest] = Field(max_length=100)
    explanation: str = Field(min_length=1, max_length=2400)
    summary: str = Field(min_length=1, max_length=800)


class LabTestExplanation(ModelLabTest):
    flag: Literal["Low", "Normal", "High", "Not flagged"]


class ReportExplanation(BaseModel):
    report_id: UUID
    tests: list[LabTestExplanation]
    explanation: str
    summary: str
    disclaimer: str
    cached: bool = False


class AIConsentUpdate(BaseModel):
    consent_ai: bool


class AIConsentResponse(BaseModel):
    consent_ai: bool
