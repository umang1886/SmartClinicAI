from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable
from uuid import UUID

from app.core.errors import APIError


@dataclass(frozen=True)
class StockAllocation:
    batch_id: UUID
    quantity: int
    unit_price_paise: int


@dataclass(frozen=True)
class StockBatch:
    id: UUID
    expiry_date: date
    received_at: datetime
    qty_available: int
    selling_price_paise: int


def allocate_fefo_batches(
    required_quantity: int,
    batches: Iterable[StockBatch],
    today: date,
) -> list[StockAllocation]:
    if required_quantity <= 0:
        raise APIError(422, "DISPENSE_QUANTITY_INVALID", "Dispense quantity must be greater than zero.")

    eligible = [
        batch
        for batch in batches
        if batch.expiry_date > today and batch.qty_available > 0
    ]
    eligible.sort(
        key=lambda batch: (
            batch.expiry_date,
            batch.received_at,
            str(batch.id),
        )
    )

    remaining = required_quantity
    allocations: list[StockAllocation] = []
    for batch in eligible:
        allocated = min(remaining, batch.qty_available)
        if allocated:
            allocations.append(
                StockAllocation(
                    batch_id=batch.id,
                    quantity=allocated,
                    unit_price_paise=batch.selling_price_paise,
                )
            )
            remaining -= allocated
        if remaining == 0:
            return allocations

    raise APIError(409, "INSUFFICIENT_STOCK", "There is not enough unexpired stock for that quantity.")


def validate_reason(reason: str) -> str:
    normalized = reason.strip()
    if not normalized:
        raise APIError(422, "STOCK_ADJUSTMENT_REASON_REQUIRED", "Provide a reason for the stock adjustment.")
    return normalized
