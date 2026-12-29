from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CommunicationConsentUpdate(BaseModel):
    consent_calls: bool
    consent_whatsapp: bool


class CommunicationConsentResponse(BaseModel):
    consent_calls: bool
    consent_whatsapp: bool


class CallRequestResponse(BaseModel):
    call_id: UUID
    status: Literal["requested", "mock"]
    message: str


class VoiceUtteranceIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_name: str | None = Field(default=None, max_length=120)
    speciality: str | None = Field(default=None, max_length=100)
    appointment_date: date | None = None
    slot_choice: Literal[1, 2, 3] | None = None
    confirmation: Literal["yes", "no", "unclear"] = "unclear"
