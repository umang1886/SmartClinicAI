from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


class PharmacyPrescriptionItem(BaseModel):
    id: UUID
    medicine_id: UUID
    medicine_name: str
    manufacturer: str
    unit: str
    dosage: str
    frequency: str
    duration: str
    quantity: int
    instructions: str
    status: Literal["pending", "dispensed", "unavailable", "declined"]
    status_reason: str | None
    available_quantity: int


class PharmacyVerificationGrantResponse(BaseModel):
    grant_id: UUID
    visit_id: UUID
    visit_code: str
    patient_code: str
    patient_name: str
    expires_at: datetime
    prescriptions: list[PharmacyPrescriptionItem]


class PharmacyVisitResponse(BaseModel):
    id: UUID
    visit_code: str
    visit_date: date
    visit_status: str
    patient_code: str
    patient_name: str
    prescriptions: list[PharmacyPrescriptionItem]


class PharmacyPrescriptionUpdate(BaseModel):
    status: Literal["dispensed", "unavailable", "declined"]
    quantity: int | None = Field(default=None, gt=0, le=10000)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def validate_action(self) -> "PharmacyPrescriptionUpdate":
        if self.status == "dispensed" and self.quantity is None:
            raise ValueError("Confirm the quantity dispensed.")
        if self.status in {"unavailable", "declined"} and not self.reason:
            raise ValueError("A reason is required when a medicine is unavailable or declined.")
        if self.status in {"unavailable", "declined"} and self.quantity is not None:
            raise ValueError("Do not enter a quantity when marking the medicine unavailable or declined.")
        return self


class PharmacyDashboard(BaseModel):
    pending_prescriptions: int
    medicines_to_dispense: int
    low_stock_medicines: int
    expiring_batches: int
    expired_batches: int
    near_expiry_days: int


class InventoryItem(BaseModel):
    id: UUID
    name: str
    manufacturer: str
    unit: str
    min_stock: int
    on_hand_quantity: int
    available_quantity: int
    nearest_expiry: date | None
    low_stock: bool


class MedicineBatch(BaseModel):
    id: UUID
    medicine_id: UUID
    medicine_name: str
    supplier_name: str | None
    batch_no: str
    expiry_date: date
    purchase_price_paise: int
    selling_price_paise: int
    qty_available: int
    expired: bool
    expiring_soon: bool


class Supplier(BaseModel):
    id: UUID
    name: str
    phone: str | None
    email: EmailStr | None
    address: str
    is_active: bool


class SupplierCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    phone: str | None = Field(default=None, max_length=40)
    email: EmailStr | None = None
    address: str = Field(default="", max_length=1000)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Supplier name is required.")
        return normalized

    @field_validator("address")
    @classmethod
    def trim_address(cls, value: str) -> str:
        return value.strip()

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str | None) -> str | None:
        normalized = value.strip() if value is not None else ""
        return normalized or None


class PurchaseItemInput(BaseModel):
    medicine_id: UUID
    batch_no: str = Field(min_length=1, max_length=80)
    expiry_date: date
    quantity: int = Field(gt=0, le=100000)
    purchase_price_paise: int = Field(ge=0, le=100000000)
    selling_price_paise: int = Field(ge=0, le=100000000)

    @field_validator("batch_no")
    @classmethod
    def trim_batch_no(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Batch number is required.")
        return normalized


class PurchaseCreate(BaseModel):
    supplier_id: UUID
    invoice_reference: str = Field(min_length=1, max_length=120)
    items: list[PurchaseItemInput] = Field(min_length=1, max_length=100)

    @field_validator("invoice_reference")
    @classmethod
    def trim_invoice_reference(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Supplier invoice reference is required.")
        return normalized

    @model_validator(mode="after")
    def require_unique_batches(self) -> "PurchaseCreate":
        keys = [(item.medicine_id, item.batch_no.casefold()) for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("A medicine batch can only appear once per purchase.")
        return self


class PurchaseCreated(BaseModel):
    id: UUID
    invoice_reference: str
    item_count: int


class StockAdjustmentInput(BaseModel):
    batch_id: UUID
    type: Literal["return", "damage", "expired"]
    quantity: int = Field(gt=0, le=100000)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A reason is required.")
        return normalized


class StockMovementHistory(BaseModel):
    id: UUID
    movement_type: Literal["purchase", "dispense", "return", "damage", "expired"]
    quantity: int
    medicine_name: str
    batch_no: str
    visit_code: str | None
    reason: str | None
    actor_name: str | None
    created_at: datetime


class PharmacyAlert(BaseModel):
    type: Literal["low_stock", "expiring", "expired"]
    medicine_id: UUID
    medicine_name: str
    batch_id: UUID | None
    batch_no: str | None
    quantity: int
    min_stock: int | None
    expiry_date: date | None
