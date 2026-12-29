import logging
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.pharmacy import (
    InventoryItem,
    MedicineBatch,
    PharmacyAlert,
    PharmacyDashboard,
    PharmacyPrescriptionItem,
    PharmacyPrescriptionUpdate,
    PharmacyVisitResponse,
    PurchaseCreate,
    PurchaseCreated,
    StockAdjustmentInput,
    StockMovementHistory,
    Supplier,
    SupplierCreate,
)
from app.services.pharmacy import StockBatch, allocate_fefo_batches
from app.services.visits import recompute_visit_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/pharmacy", tags=["pharmacy"])
pharmacist_role = require_role("pharmacist")
pharmacist_profile = Annotated[AuthProfile, Depends(pharmacist_role)]
database_session = Annotated[Session, Depends(get_db)]


def _require_pharmacy_grant(db: Session, profile: AuthProfile, visit_id: UUID) -> dict[str, object]:
    grant = db.execute(
        text(
            """
            select grant_row.id, grant_row.patient_id, grant_row.visit_id
            from public.verification_grants as grant_row
            where grant_row.staff_user_id = :staff_user_id
              and grant_row.visit_id = :visit_id
              and grant_row.purpose = 'pharmacy'
              and grant_row.expires_at > now()
            order by grant_row.expires_at desc
            limit 1
            """
        ),
        {"staff_user_id": profile.id, "visit_id": visit_id},
    ).mappings().one_or_none()
    if grant is None:
        raise APIError(403, "VISIT_VERIFICATION_REQUIRED", "Verify the patient by OTP before accessing this prescription.")
    return dict(grant)


def _integrity_constraint_name(error: IntegrityError) -> str | None:
    diagnostic = getattr(error.orig, "diag", None)
    name = getattr(diagnostic, "constraint_name", None)
    return name if isinstance(name, str) else None


def _pharmacy_visit_response(db: Session, visit_id: UUID) -> PharmacyVisitResponse:
    visit = db.execute(
        text(
            """
            select visit.id, visit.visit_code, visit.visit_date, visit.status as visit_status,
                   patient.patient_code, patient.full_name as patient_name
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            where visit.id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if visit is None:
        raise APIError(404, "VISIT_NOT_FOUND", "Visit not found.")
    rows = db.execute(
        text(
            """
            select item.id, item.medicine_id, medicine.name as medicine_name,
                   medicine.manufacturer, medicine.unit, item.dosage, item.frequency,
                   item.duration, item.quantity, item.instructions, item.status,
                   item.status_reason,
                   coalesce((
                       select sum(batch.qty_available)
                       from public.medicine_batches as batch
                       where batch.medicine_id = medicine.id
                         and batch.expiry_date > current_date
                   ), 0) as available_quantity
            from public.prescriptions as prescription
            join public.prescription_items as item on item.prescription_id = prescription.id
            join public.medicines as medicine on medicine.id = item.medicine_id
            where prescription.visit_id = :visit_id
              and prescription.approved_at is not null
            order by medicine.name
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    return PharmacyVisitResponse(
        **dict(visit),
        prescriptions=[PharmacyPrescriptionItem.model_validate(dict(row)) for row in rows],
    )


@router.get("/dashboard", response_model=PharmacyDashboard)
def get_pharmacy_dashboard(
    _profile: pharmacist_profile,
    db: database_session,
) -> PharmacyDashboard:
    _ = _profile
    result = db.execute(
        text(
            """
            select
                (
                    select count(distinct prescription.id)
                    from public.prescriptions as prescription
                    join public.prescription_items as item on item.prescription_id = prescription.id
                    join public.visits as visit on visit.id = prescription.visit_id
                    where prescription.approved_at is not null
                      and item.status = 'pending'
                      and visit.status not in ('paid', 'cancelled')
                ) as pending_prescriptions,
                (
                    select count(*)
                    from public.prescriptions as prescription
                    join public.prescription_items as item on item.prescription_id = prescription.id
                    join public.visits as visit on visit.id = prescription.visit_id
                    where prescription.approved_at is not null
                      and item.status = 'pending'
                      and visit.status not in ('paid', 'cancelled')
                ) as medicines_to_dispense,
                (
                    select count(*) from (
                        select medicine.id
                        from public.medicines as medicine
                        left join public.medicine_batches as batch
                          on batch.medicine_id = medicine.id
                        where medicine.is_active = true
                        group by medicine.id, medicine.min_stock
                        having medicine.min_stock > 0
                           and coalesce(
                               sum(batch.qty_available) filter (where batch.expiry_date > current_date),
                               0
                           ) < medicine.min_stock
                    ) as low_stock
                ) as low_stock_medicines,
                (
                    select count(*) from public.medicine_batches as batch
                    where batch.qty_available > 0
                      and batch.expiry_date > current_date
                      and batch.expiry_date <= current_date + make_interval(days => :near_expiry_days)
                ) as expiring_batches,
                (
                    select count(*) from public.medicine_batches as batch
                    where batch.qty_available > 0
                      and batch.expiry_date <= current_date
                ) as expired_batches,
                :near_expiry_days as near_expiry_days
            """
        ),
        {"near_expiry_days": get_settings().pharmacy_near_expiry_days},
    ).mappings().one()
    return PharmacyDashboard.model_validate(dict(result))


@router.get("/alerts", response_model=list[PharmacyAlert])
def list_pharmacy_alerts(
    _profile: pharmacist_profile,
    db: database_session,
) -> list[PharmacyAlert]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select 'low_stock' as type, medicine.id as medicine_id, medicine.name as medicine_name,
                   null::uuid as batch_id, null::text as batch_no,
                   coalesce(
                       sum(batch.qty_available) filter (where batch.expiry_date > current_date),
                       0
                   ) as quantity,
                   medicine.min_stock, null::date as expiry_date
            from public.medicines as medicine
            left join public.medicine_batches as batch on batch.medicine_id = medicine.id
            where medicine.is_active = true
            group by medicine.id, medicine.name, medicine.min_stock
            having medicine.min_stock > 0
               and coalesce(
                   sum(batch.qty_available) filter (where batch.expiry_date > current_date),
                   0
               ) < medicine.min_stock
            union all
            select case
                       when batch.expiry_date <= current_date then 'expired'
                       else 'expiring'
                   end as type,
                   medicine.id as medicine_id, medicine.name as medicine_name,
                   batch.id as batch_id, batch.batch_no,
                   batch.qty_available as quantity, null::integer as min_stock,
                   batch.expiry_date
            from public.medicine_batches as batch
            join public.medicines as medicine on medicine.id = batch.medicine_id
            where medicine.is_active = true
              and batch.qty_available > 0
              and batch.expiry_date <= current_date + make_interval(days => :near_expiry_days)
            order by expiry_date nulls last, medicine_name
            """
        ),
        {"near_expiry_days": get_settings().pharmacy_near_expiry_days},
    ).mappings().all()
    return [PharmacyAlert.model_validate(dict(row)) for row in rows]


@router.get("/inventory", response_model=list[InventoryItem])
def list_inventory(
    _profile: pharmacist_profile,
    db: database_session,
    search: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
) -> list[InventoryItem]:
    _ = _profile
    search_term = f"%{search.strip()}%" if search and search.strip() else None
    rows = db.execute(
        text(
            """
            select medicine.id, medicine.name, medicine.manufacturer, medicine.unit,
                   medicine.min_stock,
                   coalesce(sum(batch.qty_available), 0) as on_hand_quantity,
                   coalesce(
                       sum(batch.qty_available) filter (where batch.expiry_date > current_date),
                       0
                   ) as available_quantity,
                   min(batch.expiry_date) filter (
                       where batch.qty_available > 0 and batch.expiry_date >= current_date
                   ) as nearest_expiry,
                   (
                       medicine.min_stock > 0
                       and coalesce(
                           sum(batch.qty_available) filter (where batch.expiry_date > current_date),
                           0
                       ) < medicine.min_stock
                   ) as low_stock
            from public.medicines as medicine
            left join public.medicine_batches as batch on batch.medicine_id = medicine.id
            where medicine.is_active = true
              and (
                  cast(:search as text) is null
                  or medicine.name ilike cast(:search as text)
                  or medicine.manufacturer ilike cast(:search as text)
              )
            group by medicine.id, medicine.name, medicine.manufacturer, medicine.unit, medicine.min_stock
            order by medicine.name
            """
        ),
        {"search": search_term},
    ).mappings().all()
    return [InventoryItem.model_validate(dict(row)) for row in rows]


@router.get("/batches", response_model=list[MedicineBatch])
def list_medicine_batches(
    _profile: pharmacist_profile,
    db: database_session,
    medicine_id: UUID | None = None,
) -> list[MedicineBatch]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select batch.id, batch.medicine_id, medicine.name as medicine_name,
                   supplier.name as supplier_name, batch.batch_no, batch.expiry_date,
                   batch.purchase_price_paise, batch.selling_price_paise, batch.qty_available,
                   batch.expiry_date <= current_date as expired,
                   (
                       batch.expiry_date > current_date
                       and batch.expiry_date <= current_date + make_interval(days => :near_expiry_days)
                   ) as expiring_soon
            from public.medicine_batches as batch
            join public.medicines as medicine on medicine.id = batch.medicine_id
            left join public.suppliers as supplier on supplier.id = batch.supplier_id
            where (
                cast(:medicine_id as uuid) is null
                or batch.medicine_id = cast(:medicine_id as uuid)
            )
            order by batch.expiry_date, batch.received_at, medicine.name
            """
        ),
        {
            "medicine_id": medicine_id,
            "near_expiry_days": get_settings().pharmacy_near_expiry_days,
        },
    ).mappings().all()
    return [MedicineBatch.model_validate(dict(row)) for row in rows]


@router.get("/suppliers", response_model=list[Supplier])
def list_suppliers(_profile: pharmacist_profile, db: database_session) -> list[Supplier]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select id, name, phone, email, address, is_active
            from public.suppliers
            order by is_active desc, name
            """
        )
    ).mappings().all()
    return [Supplier.model_validate(dict(row)) for row in rows]


@router.post("/suppliers", response_model=Supplier, status_code=201)
def create_supplier(
    payload: SupplierCreate,
    profile: pharmacist_profile,
    db: database_session,
) -> Supplier:
    if not payload.name.strip():
        raise APIError(422, "SUPPLIER_NAME_REQUIRED", "Supplier name is required.")
    try:
        row = db.execute(
            text(
                """
                insert into public.suppliers (name, phone, email, address)
                values (:name, :phone, :email, :address)
                returning id, name, phone, email, address, is_active
                """
            ),
            {
                "name": payload.name.strip(),
                "phone": payload.phone.strip() if payload.phone else None,
                "email": str(payload.email) if payload.email else None,
                "address": payload.address.strip(),
            },
        ).mappings().one()
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'pharmacy.supplier_created', 'supplier', :supplier_id)
                """
            ),
            {"user_id": profile.id, "supplier_id": row["id"]},
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if _integrity_constraint_name(error) != "suppliers_name_key":
            raise
        raise APIError(409, "SUPPLIER_ALREADY_EXISTS", "A supplier with that name already exists.") from error
    return Supplier.model_validate(dict(row))


@router.get("/purchases", response_model=list[PurchaseCreated])
def list_purchases(_profile: pharmacist_profile, db: database_session) -> list[PurchaseCreated]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select purchase.id, purchase.invoice_reference, count(item.id)::integer as item_count
            from public.purchases as purchase
            left join public.purchase_items as item on item.purchase_id = purchase.id
            group by purchase.id
            order by purchase.received_at desc
            limit 100
            """
        )
    ).mappings().all()
    return [PurchaseCreated.model_validate(dict(row)) for row in rows]


@router.post("/purchases", response_model=PurchaseCreated, status_code=201)
def receive_purchase(
    payload: PurchaseCreate,
    profile: pharmacist_profile,
    db: database_session,
) -> PurchaseCreated:
    if not payload.invoice_reference.strip():
        raise APIError(422, "PURCHASE_REFERENCE_REQUIRED", "Supplier invoice reference is required.")
    supplier = db.execute(
        text("select id from public.suppliers where id = :id and is_active = true"),
        {"id": payload.supplier_id},
    ).scalar_one_or_none()
    if supplier is None:
        raise APIError(404, "SUPPLIER_NOT_FOUND", "Choose an active supplier.")
    today = db.execute(text("select current_date")).scalar_one()
    if any(item.expiry_date <= today for item in payload.items):
        raise APIError(422, "BATCH_ALREADY_EXPIRED", "Received batches must have an expiry date in the future.")

    try:
        purchase_id = db.execute(
            text(
                """
                insert into public.purchases (supplier_id, invoice_reference, status, created_by)
                values (:supplier_id, :invoice_reference, 'received', :created_by)
                returning id
                """
            ),
            {
                "supplier_id": payload.supplier_id,
                "invoice_reference": payload.invoice_reference.strip(),
                "created_by": profile.id,
            },
        ).scalar_one()
        for item in payload.items:
            medicine_is_active = db.execute(
                text("select 1 from public.medicines where id = :id and is_active = true"),
                {"id": item.medicine_id},
            ).scalar_one_or_none()
            if medicine_is_active is None:
                raise APIError(422, "MEDICINE_NOT_AVAILABLE", "Choose an active medicine from the clinic catalog.")
            batch_id = db.execute(
                text(
                    """
                    insert into public.medicine_batches (
                        medicine_id, supplier_id, batch_no, expiry_date,
                        purchase_price_paise, selling_price_paise, qty_available
                    )
                    values (
                        :medicine_id, :supplier_id, :batch_no, :expiry_date,
                        :purchase_price_paise, :selling_price_paise, :quantity
                    )
                    on conflict (medicine_id, batch_no) do update
                    set qty_available = public.medicine_batches.qty_available + excluded.qty_available
                    where public.medicine_batches.supplier_id = excluded.supplier_id
                      and public.medicine_batches.expiry_date = excluded.expiry_date
                      and public.medicine_batches.purchase_price_paise = excluded.purchase_price_paise
                      and public.medicine_batches.selling_price_paise = excluded.selling_price_paise
                    returning id
                    """
                ),
                {
                    "medicine_id": item.medicine_id,
                    "supplier_id": payload.supplier_id,
                    "batch_no": item.batch_no.strip(),
                    "expiry_date": item.expiry_date,
                    "purchase_price_paise": item.purchase_price_paise,
                    "selling_price_paise": item.selling_price_paise,
                    "quantity": item.quantity,
                },
            ).scalar_one_or_none()
            if batch_id is None:
                raise APIError(
                    409,
                    "BATCH_DETAILS_CONFLICT",
                    f"Batch {item.batch_no} already exists with different supplier, expiry, or prices.",
                )
            db.execute(
                text(
                    """
                    insert into public.purchase_items (purchase_id, batch_id, quantity, purchase_price_paise)
                    values (:purchase_id, :batch_id, :quantity, :purchase_price_paise)
                    """
                ),
                {
                    "purchase_id": purchase_id,
                    "batch_id": batch_id,
                    "quantity": item.quantity,
                    "purchase_price_paise": item.purchase_price_paise,
                },
            )
            db.execute(
                text(
                    """
                    insert into public.stock_movements (batch_id, type, quantity, reference_id, user_id)
                    values (:batch_id, 'purchase', :quantity, :reference_id, :user_id)
                    """
                ),
                {
                    "batch_id": batch_id,
                    "quantity": item.quantity,
                    "reference_id": purchase_id,
                    "user_id": profile.id,
                },
            )
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'pharmacy.purchase_received', 'purchase', :purchase_id)
                """
            ),
            {"user_id": profile.id, "purchase_id": purchase_id},
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if _integrity_constraint_name(error) not in {
            "purchases_invoice_reference_key",
            "medicine_batches_medicine_id_batch_no_key",
            "purchase_items_purchase_id_batch_id_key",
            "stock_movements_batch_id_type_reference_id_key",
        }:
            raise
        raise APIError(409, "PURCHASE_CONFLICT", "The purchase reference or batch conflicts with an existing record.") from error
    return PurchaseCreated(
        id=purchase_id,
        invoice_reference=payload.invoice_reference.strip(),
        item_count=len(payload.items),
    )


@router.post("/stock-adjustments", response_model=StockMovementHistory, status_code=201)
def adjust_stock(
    payload: StockAdjustmentInput,
    profile: pharmacist_profile,
    db: database_session,
) -> StockMovementHistory:
    batch = db.execute(
        text(
            """
            select batch.id, batch.expiry_date, batch.qty_available, medicine.name as medicine_name,
                   batch.batch_no, current_date as today
            from public.medicine_batches as batch
            join public.medicines as medicine on medicine.id = batch.medicine_id
            where batch.id = :batch_id
            for update of batch
            """
        ),
        {"batch_id": payload.batch_id},
    ).mappings().one_or_none()
    if batch is None:
        raise APIError(404, "BATCH_NOT_FOUND", "Medicine batch not found.")
    if payload.quantity > batch["qty_available"]:
        raise APIError(409, "STOCK_ADJUSTMENT_EXCEEDS_BALANCE", "Adjustment quantity exceeds the batch's available stock.")
    if payload.type == "expired" and batch["expiry_date"] > batch["today"]:
        raise APIError(409, "BATCH_NOT_EXPIRED", "Only expired batches can be recorded as expired stock.")
    movement_id = uuid4()
    result = db.execute(
        text(
            """
            update public.medicine_batches
            set qty_available = qty_available - :quantity
            where id = :batch_id and qty_available >= :quantity
            """
        ),
        {"quantity": payload.quantity, "batch_id": payload.batch_id},
    )
    if result.rowcount != 1:
        db.rollback()
        raise APIError(409, "STOCK_CHANGED", "Batch stock changed. Refresh and try again.")
    db.execute(
        text(
            """
            insert into public.stock_movements (id, batch_id, type, quantity, reference_id, user_id, reason)
            values (:id, :batch_id, :type, :quantity, :reference_id, :user_id, :reason)
            """
        ),
        {
            "id": movement_id,
            "batch_id": payload.batch_id,
            "type": payload.type,
            "quantity": payload.quantity,
            "reference_id": movement_id,
            "user_id": profile.id,
            "reason": payload.reason,
        },
    )
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, :action, 'medicine_batch', :batch_id)
            """
        ),
        {
            "user_id": profile.id,
            "action": f"pharmacy.stock_{payload.type}",
            "batch_id": payload.batch_id,
        },
    )
    db.commit()
    return StockMovementHistory(
        id=movement_id,
        movement_type=payload.type,
        quantity=payload.quantity,
        medicine_name=str(batch["medicine_name"]),
        batch_no=str(batch["batch_no"]),
        visit_code=None,
        reason=payload.reason,
        actor_name=profile.full_name,
        created_at=db.execute(
            text("select created_at from public.stock_movements where id = :id"),
            {"id": movement_id},
        ).scalar_one(),
    )


@router.get("/history", response_model=list[StockMovementHistory])
def list_stock_history(_profile: pharmacist_profile, db: database_session) -> list[StockMovementHistory]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select movement.id, movement.type as movement_type, movement.quantity,
                   medicine.name as medicine_name, batch.batch_no, visit.visit_code,
                   movement.reason, profile.full_name as actor_name, movement.created_at
            from public.stock_movements as movement
            join public.medicine_batches as batch on batch.id = movement.batch_id
            join public.medicines as medicine on medicine.id = batch.medicine_id
            left join public.dispenses as dispense
              on movement.type = 'dispense' and dispense.id = movement.reference_id
            left join public.visits as visit on visit.id = dispense.visit_id
            left join public.profiles as profile on profile.id = movement.user_id
            order by movement.created_at desc
            limit 200
            """
        )
    ).mappings().all()
    return [StockMovementHistory.model_validate(dict(row)) for row in rows]


@router.get("/visits/{visit_id}", response_model=PharmacyVisitResponse)
def get_pharmacy_visit(
    visit_id: UUID,
    profile: pharmacist_profile,
    db: database_session,
) -> PharmacyVisitResponse:
    _require_pharmacy_grant(db, profile, visit_id)
    return _pharmacy_visit_response(db, visit_id)


@router.patch("/prescription-items/{item_id}", response_model=PharmacyVisitResponse)
def update_prescription_item(
    item_id: UUID,
    payload: PharmacyPrescriptionUpdate,
    profile: pharmacist_profile,
    db: database_session,
) -> PharmacyVisitResponse:
    item_reference = db.execute(
        text(
            """
            select prescription.visit_id
            from public.prescription_items as item
            join public.prescriptions as prescription on prescription.id = item.prescription_id
            where item.id = :item_id
            """
        ),
        {"item_id": item_id},
    ).mappings().one_or_none()
    if item_reference is None:
        raise APIError(404, "PRESCRIPTION_ITEM_NOT_FOUND", "Prescription item not found.")
    visit_id = item_reference["visit_id"]
    _require_pharmacy_grant(db, profile, visit_id)

    visit = db.execute(
        text("select status from public.visits where id = :visit_id for update"),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if visit is None or visit["status"] in {"paid", "cancelled"}:
        raise APIError(409, "VISIT_NOT_EDITABLE", "This visit can no longer be changed.")
    if db.execute(
        text("select 1 from public.invoices where visit_id = :visit_id"),
        {"visit_id": visit_id},
    ).scalar_one_or_none():
        db.rollback()
        raise APIError(409, "VISIT_ALREADY_INVOICED", "Prescription items cannot be changed after an invoice is created.")

    item = db.execute(
        text(
            """
            select item.id, item.medicine_id, item.quantity, item.status,
                   prescription.approved_at, medicine.name as medicine_name
            from public.prescription_items as item
            join public.prescriptions as prescription on prescription.id = item.prescription_id
            join public.medicines as medicine on medicine.id = item.medicine_id
            where item.id = :item_id and prescription.visit_id = :visit_id
            for update of item
            """
        ),
        {"item_id": item_id, "visit_id": visit_id},
    ).mappings().one_or_none()
    if item is None or item["approved_at"] is None:
        raise APIError(404, "PRESCRIPTION_ITEM_NOT_FOUND", "Approved prescription item not found.")
    if item["status"] != "pending":
        raise APIError(409, "PRESCRIPTION_ITEM_ALREADY_PROCESSED", "This prescription item has already been processed.")

    today = db.execute(text("select current_date")).scalar_one()
    batch_rows = db.execute(
        text(
            """
            select id, expiry_date, received_at, qty_available, selling_price_paise
            from public.medicine_batches
            where medicine_id = :medicine_id
              and expiry_date > current_date
              and qty_available > 0
            order by expiry_date, received_at, id
            for update
            """
        ),
        {"medicine_id": item["medicine_id"]},
    ).mappings().all()
    batches = [
        StockBatch(
            id=row["id"],
            expiry_date=row["expiry_date"],
            received_at=row["received_at"],
            qty_available=row["qty_available"],
            selling_price_paise=row["selling_price_paise"],
        )
        for row in batch_rows
    ]
    available_quantity = sum(batch.qty_available for batch in batches)

    if payload.status in {"unavailable", "declined"}:
        if payload.status == "unavailable" and available_quantity > 0:
            raise APIError(
                409,
                "UNAVAILABLE_STOCK_REMAINS",
                "Valid stock remains. Dispense a confirmed quantity, or refresh after stock changes.",
            )
        db.execute(
            text(
                """
                update public.prescription_items
                set status = :status, status_reason = :reason
                where id = :item_id and status = 'pending'
                """
            ),
            {"status": payload.status, "reason": payload.reason, "item_id": item_id},
        )
    else:
        requested_quantity = int(payload.quantity or 0)
        prescribed_quantity = int(item["quantity"])
        if requested_quantity > prescribed_quantity:
            raise APIError(422, "DISPENSE_QUANTITY_EXCEEDS_PRESCRIPTION", "Dispense quantity cannot exceed the prescribed quantity.")
        is_partial = requested_quantity < prescribed_quantity
        if is_partial and not payload.reason:
            raise APIError(422, "PARTIAL_DISPENSE_REASON_REQUIRED", "Record why the dispensed quantity is below the prescription.")
        if not is_partial and payload.reason:
            raise APIError(422, "FULL_DISPENSE_REASON_INVALID", "A reason is only needed when dispensing a partial quantity.")
        allocations = allocate_fefo_batches(requested_quantity, batches, today)
        status_reason = (
            f"Partial dispense: {requested_quantity} of {prescribed_quantity}. {payload.reason}"
            if is_partial
            else None
        )
        db.execute(
            text(
                """
                update public.prescription_items
                set status = 'dispensed', status_reason = :status_reason
                where id = :item_id and status = 'pending'
                """
            ),
            {"status_reason": status_reason, "item_id": item_id},
        )
        for allocation in allocations:
            result = db.execute(
                text(
                    """
                    update public.medicine_batches
                    set qty_available = qty_available - :quantity
                    where id = :batch_id and qty_available >= :quantity
                    """
                ),
                {"quantity": allocation.quantity, "batch_id": allocation.batch_id},
            )
            if result.rowcount != 1:
                db.rollback()
                raise APIError(409, "STOCK_CHANGED", "Batch stock changed. Refresh the prescription and try again.")
            dispense_id = db.execute(
                text(
                    """
                    insert into public.dispenses (
                        prescription_item_id, batch_id, visit_id, qty, unit_price_paise
                    )
                    values (:item_id, :batch_id, :visit_id, :quantity, :unit_price)
                    returning id
                    """
                ),
                {
                    "item_id": item_id,
                    "batch_id": allocation.batch_id,
                    "visit_id": visit_id,
                    "quantity": allocation.quantity,
                    "unit_price": allocation.unit_price_paise,
                },
            ).scalar_one()
            db.execute(
                text(
                    """
                    insert into public.stock_movements (
                        batch_id, type, quantity, reference_id, user_id
                    )
                    values (:batch_id, 'dispense', :quantity, :reference_id, :user_id)
                    """
                ),
                {
                    "batch_id": allocation.batch_id,
                    "quantity": allocation.quantity,
                    "reference_id": dispense_id,
                    "user_id": profile.id,
                },
            )
            db.execute(
                text(
                    """
                    insert into public.charges (
                        visit_id, type, source_id, description, qty, unit_price_paise
                    )
                    values (:visit_id, 'medicine', :source_id, :description, :quantity, :unit_price)
                    on conflict (type, source_id) do nothing
                    """
                ),
                {
                    "visit_id": visit_id,
                    "source_id": dispense_id,
                    "description": str(item["medicine_name"]),
                    "quantity": allocation.quantity,
                    "unit_price": allocation.unit_price_paise,
                },
            )

    recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, :action, 'prescription_item', :item_id)
            """
        ),
        {
            "user_id": profile.id,
            "action": f"pharmacy.prescription_{payload.status}",
            "item_id": item_id,
        },
    )
    db.commit()
    return _pharmacy_visit_response(db, visit_id)
