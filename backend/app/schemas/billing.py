from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


InvoiceStatus = Literal["unpaid", "paid", "void"]
PaymentMethod = Literal["cash", "upi", "online"]
PaymentStatus = Literal["pending", "verified", "failed"]


class InvoiceCharge(BaseModel):
    description: str
    qty: int
    unit_price_paise: int
    total_paise: int


class InvoicePayment(BaseModel):
    id: UUID
    method: PaymentMethod
    amount_paise: int
    reference: str | None
    status: PaymentStatus
    created_at: datetime


class InvoiceDetail(BaseModel):
    id: UUID
    invoice_no: str
    visit_code: str
    patient_code: str
    patient_name: str
    total_paise: int
    status: InvoiceStatus
    created_at: datetime
    charges: list[InvoiceCharge]
    payments: list[InvoicePayment]
    receipt_available: bool


class BillingWorkItem(BaseModel):
    visit_id: UUID
    visit_code: str
    patient_code: str
    patient_name: str
    doctor_name: str
    status: str
    total_paise: int
    invoice_id: UUID | None
    invoice_no: str | None
    invoice_status: InvoiceStatus | None


class RecordPaymentRequest(BaseModel):
    method: Literal["cash", "upi"]
    amount_paise: int = Field(gt=0)
    reference: str | None = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def validate_reference(self) -> "RecordPaymentRequest":
        if self.reference is not None:
            self.reference = self.reference.strip() or None
        if self.method == "upi" and not self.reference:
            raise ValueError("A UPI transaction reference is required.")
        return self


class CheckoutOrder(BaseModel):
    provider: Literal["mock", "razorpay"]
    order_id: str
    key_id: str | None
    amount_paise: int
    currency: Literal["INR"] = "INR"
    invoice_no: str


class PaymentVerificationRequest(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]+$")
    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9]+$")
    razorpay_signature: str = Field(pattern=r"^[A-Fa-f0-9]{64}$")


class ReceiptLink(BaseModel):
    url: str
    expires_in_seconds: int


class PaymentCompleted(BaseModel):
    invoice: InvoiceDetail
    receipt: ReceiptLink
