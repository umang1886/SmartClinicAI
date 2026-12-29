import logging
from datetime import datetime, time, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.laboratory import (
    LabDashboard,
    LabOrderStatusUpdate,
    LabReportSummary,
    LabWorklistItem,
    LabWorklistSection,
    LabVisitResponse,
    ReportUploadResponse,
    SignedReportURL,
    VerifiedOrderItem,
)
from app.services.appointments import INDIA_TIME
from app.services.laboratory import validate_lab_report_pdf
from app.services.notifications import queue_lab_report_notification
from app.services.storage import (
    SIGNED_URL_TTL_SECONDS,
    create_signed_url,
    delete_object,
    upload_pdf,
)
from app.services.visits import recompute_visit_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/lab", tags=["laboratory"])
lab_role = require_role("lab_staff")
lab_profile = Annotated[AuthProfile, Depends(lab_role)]
database_session = Annotated[Session, Depends(get_db)]

_NEXT_ORDER_STATUS = {
    "ordered": {"sample_collected", "declined"},
    "sample_collected": {"in_progress", "declined"},
    "in_progress": {"completed", "declined"},
}
_WORKLIST_ORDER_FILTERS = {
    "ordered": "item.status = 'ordered'",
    "sample_collected": "item.status = 'sample_collected'",
    "in_progress": "item.status = 'in_progress'",
    "reports_to_upload": """
        item.status = 'completed'
        and not exists (
            select 1
            from public.lab_report_items as report_item
            join public.lab_reports as report on report.id = report_item.report_id
            where report_item.order_item_id = item.id
              and report.visit_id = item.visit_id
        )
    """,
}


def _active_visit_grant(db: Session, profile: AuthProfile, visit_id: UUID) -> dict[str, object] | None:
    grant = db.execute(
        text(
            """
            select grant_row.id, grant_row.patient_id, grant_row.visit_id
            from public.verification_grants as grant_row
            where grant_row.staff_user_id = :staff_user_id
              and grant_row.visit_id = :visit_id
              and grant_row.purpose = 'lab'
              and grant_row.expires_at > now()
            order by grant_row.expires_at desc
            limit 1
            """
        ),
        {"staff_user_id": profile.id, "visit_id": visit_id},
    ).mappings().one_or_none()
    return dict(grant) if grant is not None else None


def _require_visit_grant(db: Session, profile: AuthProfile, visit_id: UUID) -> dict[str, object]:
    grant = _active_visit_grant(db, profile, visit_id)
    if grant is None:
        raise APIError(403, "VISIT_VERIFICATION_REQUIRED", "Verify the patient by OTP before accessing this visit.")
    return grant


def _require_visit_access(db: Session, profile: AuthProfile, visit_id: UUID) -> dict[str, object]:
    grant = _active_visit_grant(db, profile, visit_id)
    if grant is not None:
        return grant
    progressed_visit = db.execute(
        text(
            """
            select visit.id as visit_id, visit.patient_id
            from public.visits as visit
            where visit.id = :visit_id
              and visit.status not in ('paid', 'cancelled')
              and exists (
                  select 1
                  from public.lab_order_items as item
                  where item.visit_id = visit.id
                    and item.status in ('sample_collected', 'in_progress', 'completed')
              )
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if progressed_visit is None:
        raise APIError(403, "VISIT_VERIFICATION_REQUIRED", "Verify a new order before accessing this visit.")
    return dict(progressed_visit)


def _report_summaries(db: Session, visit_id: UUID) -> list[LabReportSummary]:
    rows = db.execute(
        text(
            """
            select report.id, patient.full_name as patient_name, patient.patient_code,
                   visit.visit_code, report.uploaded_at,
                   coalesce(
                       array_agg(distinct test.name) filter (where test.name is not null),
                       array[]::text[]
                   ) as test_names
            from public.lab_reports as report
            join public.visits as visit on visit.id = report.visit_id
            join public.patients as patient on patient.id = report.patient_id
            left join public.lab_report_items as report_item on report_item.report_id = report.id
            left join public.lab_order_items as order_item on order_item.id = report_item.order_item_id
            left join public.lab_tests as test on test.id = order_item.lab_test_id
            where report.visit_id = :visit_id
            group by report.id, patient.full_name, patient.patient_code, visit.visit_code
            order by report.uploaded_at desc
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    return [LabReportSummary.model_validate(dict(row)) for row in rows]


def _lab_visit_response(db: Session, visit_id: UUID) -> LabVisitResponse:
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
    ).mappings().one()
    orders = db.execute(
        text(
            """
            select item.id, test.name, test.code, item.price_paise,
                   item.status, item.status_reason
            from public.lab_order_items as item
            join public.lab_tests as test on test.id = item.lab_test_id
            where item.visit_id = :visit_id
            order by test.name
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    return LabVisitResponse(
        **dict(visit),
        orders=[VerifiedOrderItem.model_validate(dict(row)) for row in orders],
        reports=_report_summaries(db, visit_id),
    )


@router.get("/dashboard", response_model=LabDashboard)
def get_lab_dashboard(
    _profile: lab_profile,
    db: database_session,
) -> LabDashboard:
    today = datetime.now(INDIA_TIME).date()
    day_start = datetime.combine(today, time.min, INDIA_TIME)
    day_end = day_start + timedelta(days=1)
    counts = db.execute(
        text(
            """
            select
                count(*) filter (where item.status = 'ordered') as new_orders,
                count(*) filter (where item.status = 'sample_collected') as pending_samples,
                count(*) filter (where item.status = 'in_progress') as in_progress,
                count(*) filter (
                    where item.status = 'completed'
                      and not exists (
                          select 1
                          from public.lab_report_items as report_item
                          join public.lab_reports as report on report.id = report_item.report_id
                          where report_item.order_item_id = item.id
                            and report.visit_id = item.visit_id
                      )
                ) as reports_awaiting_upload,
                (
                    select count(*)
                    from public.lab_reports as report
                    where report.uploaded_at >= :day_start
                      and report.uploaded_at < :day_end
                ) as completed_today
            from public.lab_order_items as item
            join public.visits as visit on visit.id = item.visit_id
            where visit.status not in ('paid', 'cancelled')
            """
        ),
        {"day_start": day_start, "day_end": day_end},
    ).mappings().one()
    return LabDashboard.model_validate(dict(counts))


@router.get("/worklist/{section}", response_model=list[LabWorklistItem])
def get_lab_worklist(
    section: LabWorklistSection,
    _profile: lab_profile,
    db: database_session,
) -> list[LabWorklistItem]:
    if section == "completed_today":
        today = datetime.now(INDIA_TIME).date()
        day_start = datetime.combine(today, time.min, INDIA_TIME)
        day_end = day_start + timedelta(days=1)
        rows = db.execute(
            text(
                """
                select report.id, report.visit_id, report.id as report_id,
                       patient.full_name as patient_name, patient.patient_code,
                       visit.visit_code,
                       coalesce(
                           array_agg(distinct test.name) filter (where test.name is not null),
                           array[]::text[]
                       ) as test_names,
                       report.uploaded_at as occurred_at,
                       'uploaded'::text as status
                from public.lab_reports as report
                join public.visits as visit on visit.id = report.visit_id
                join public.patients as patient on patient.id = report.patient_id
                left join public.lab_report_items as report_item on report_item.report_id = report.id
                left join public.lab_order_items as order_item on order_item.id = report_item.order_item_id
                left join public.lab_tests as test on test.id = order_item.lab_test_id
                where report.uploaded_at >= :day_start
                  and report.uploaded_at < :day_end
                group by report.id, report.visit_id, patient.full_name,
                         patient.patient_code, visit.visit_code
                order by report.uploaded_at desc
                """
            ),
            {"day_start": day_start, "day_end": day_end},
        ).mappings().all()
    else:
        order_filter = _WORKLIST_ORDER_FILTERS.get(section)
        if order_filter is None:
            raise APIError(422, "INVALID_WORKLIST_SECTION", "Choose a valid laboratory worklist.")
        rows = db.execute(
            text(
                f"""
                select visit.id, visit.id as visit_id, patient.full_name as patient_name,
                       patient.patient_code, visit.visit_code,
                       coalesce(
                           array_agg(distinct test.name) filter (where test.name is not null),
                           array[]::text[]
                       ) as test_names,
                       max(item.updated_at) as occurred_at,
                       item.status
                from public.lab_order_items as item
                join public.lab_tests as test on test.id = item.lab_test_id
                join public.visits as visit on visit.id = item.visit_id
                join public.patients as patient on patient.id = visit.patient_id
                where visit.status not in ('paid', 'cancelled')
                  and {order_filter}
                group by visit.id, patient.full_name, patient.patient_code,
                         visit.visit_code, item.status
                order by occurred_at desc, patient.patient_code
                """
            )
        ).mappings().all()
    return [LabWorklistItem.model_validate(dict(row)) for row in rows]


@router.get("/visits/{visit_id}", response_model=LabVisitResponse)
def get_lab_visit(
    visit_id: UUID,
    profile: lab_profile,
    db: database_session,
) -> LabVisitResponse:
    _require_visit_access(db, profile, visit_id)
    return _lab_visit_response(db, visit_id)


@router.patch("/order-items/{order_item_id}", response_model=LabVisitResponse)
def update_lab_order_status(
    order_item_id: UUID,
    payload: LabOrderStatusUpdate,
    profile: lab_profile,
    db: database_session,
) -> LabVisitResponse:
    item_reference = db.execute(
        text("select id, visit_id, status from public.lab_order_items where id = :id"),
        {"id": order_item_id},
    ).mappings().one_or_none()
    if item_reference is None:
        raise APIError(404, "LAB_ORDER_NOT_FOUND", "Lab order not found.")
    visit_id = item_reference["visit_id"]
    if item_reference["status"] == "ordered":
        _require_visit_grant(db, profile, visit_id)
    else:
        _require_visit_access(db, profile, visit_id)
    item = db.execute(
        text(
            """
            select id, visit_id, status, price_paise
            from public.lab_order_items
            where id = :id and visit_id = :visit_id
            for update
            """
        ),
        {"id": order_item_id, "visit_id": visit_id},
    ).mappings().one_or_none()
    if item is None:
        raise APIError(404, "LAB_ORDER_NOT_FOUND", "Lab order not found.")
    if payload.status == item["status"]:
        return _lab_visit_response(db, visit_id)
    if payload.status not in _NEXT_ORDER_STATUS.get(str(item["status"]), set()):
        raise APIError(409, "LAB_STATUS_TRANSITION_INVALID", "That lab order status transition is not allowed.")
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
        raise APIError(409, "VISIT_ALREADY_INVOICED", "Lab orders cannot be changed after an invoice is created.")
    db.execute(
        text(
            """
            update public.lab_order_items
            set status = :status, status_reason = :status_reason
            where id = :id
            """
        ),
        {"status": payload.status, "status_reason": payload.status_reason, "id": order_item_id},
    )
    if payload.status == "completed":
        test = db.execute(
            text(
                """
                select test.name from public.lab_order_items as item
                join public.lab_tests as test on test.id = item.lab_test_id
                where item.id = :id
                """
            ),
            {"id": order_item_id},
        ).mappings().one()
        db.execute(
            text(
                """
                insert into public.charges (
                    visit_id, type, source_id, description, qty, unit_price_paise
                )
                values (:visit_id, 'lab', :source_id, :description, 1, :price)
                on conflict (type, source_id) do nothing
                """
            ),
            {
                "visit_id": visit_id,
                "source_id": order_item_id,
                "description": str(test["name"]),
                "price": item["price_paise"],
            },
        )
    recompute_visit_status(db, visit_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'lab.order_status_updated', 'lab_order_item', :order_item_id)
            """
        ),
        {"user_id": profile.id, "order_item_id": order_item_id},
    )
    db.commit()
    return _lab_visit_response(db, visit_id)


@router.post("/visits/{visit_id}/reports", response_model=ReportUploadResponse, status_code=201)
def upload_lab_report(
    visit_id: UUID,
    profile: lab_profile,
    db: database_session,
    file: Annotated[UploadFile, File()],
    order_item_ids: Annotated[list[UUID], Form()],
) -> ReportUploadResponse:
    grant = _require_visit_access(db, profile, visit_id)
    if not order_item_ids:
        raise APIError(422, "REPORT_TESTS_REQUIRED", "Select at least one completed test for this report.")
    if len(set(order_item_ids)) != len(order_item_ids):
        raise APIError(422, "REPORT_TESTS_DUPLICATED", "Each selected test can only be linked once.")
    content = file.file.read(10 * 1024 * 1024 + 1)
    validate_lab_report_pdf(content, file.content_type)
    completed_orders = db.execute(
        text(
            """
            select id from public.lab_order_items
            where visit_id = :visit_id and id = any(:order_item_ids) and status = 'completed'
            """
        ),
        {"visit_id": visit_id, "order_item_ids": order_item_ids},
    ).mappings().all()
    if len(completed_orders) != len(order_item_ids):
        raise APIError(422, "REPORT_TEST_MISMATCH", "Link the report only to completed tests in this visit.")
    visit = db.execute(
        text("select visit_code, status from public.visits where id = :visit_id for update"),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if visit is None or visit["status"] in {"paid", "cancelled"}:
        raise APIError(409, "VISIT_NOT_EDITABLE", "This visit can no longer be changed.")
    if db.execute(
        text("select 1 from public.invoices where visit_id = :visit_id"),
        {"visit_id": visit_id},
    ).scalar_one_or_none():
        db.rollback()
        raise APIError(409, "VISIT_ALREADY_INVOICED", "Reports cannot be added after an invoice is created.")

    report_id = uuid4()
    object_path = f"{grant['patient_id']}/{visit_id}/{report_id}.pdf"
    upload_pdf(object_path, content)
    try:
        db.execute(
            text(
                """
                insert into public.lab_reports (id, visit_id, patient_id, file_path, uploaded_by)
                values (:id, :visit_id, :patient_id, :file_path, :uploaded_by)
                """
            ),
            {
                "id": report_id,
                "visit_id": visit_id,
                "patient_id": grant["patient_id"],
                "file_path": object_path,
                "uploaded_by": profile.id,
            },
        )
        for order_item_id in order_item_ids:
            db.execute(
                text("insert into public.lab_report_items (report_id, order_item_id) values (:report_id, :order_item_id)"),
                {"report_id": report_id, "order_item_id": order_item_id},
            )
        recompute_visit_status(db, visit_id)
        notification_queued = queue_lab_report_notification(
            db,
            grant["patient_id"],
            report_id,
            str(visit["visit_code"]),
        )
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'lab.report_uploaded', 'lab_report', :report_id)
                """
            ),
            {"user_id": profile.id, "report_id": report_id},
        )
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        delete_object(object_path)
        logger.exception("Could not save lab report metadata after private upload.")
        raise APIError(503, "REPORT_SAVE_FAILED", "The report could not be linked to the visit.") from error
    return ReportUploadResponse(
        report_id=report_id,
        visit_code=str(visit["visit_code"]),
        notification_status="queued" if notification_queued else "skipped",
        message=(
            "Report uploaded securely. A patient notification has been queued."
            if notification_queued
            else "Report uploaded securely. No WhatsApp notification was sent because the patient has not opted in."
        ),
    )


@router.get("/reports", response_model=list[LabReportSummary])
def list_recent_lab_reports(
    _profile: lab_profile,
    db: database_session,
) -> list[LabReportSummary]:
    rows = db.execute(
        text(
            """
            select report.id, patient.full_name as patient_name, patient.patient_code,
                   visit.visit_code, report.uploaded_at,
                   coalesce(
                       array_agg(distinct test.name) filter (where test.name is not null),
                       array[]::text[]
                   ) as test_names
            from public.lab_reports as report
            join public.visits as visit on visit.id = report.visit_id
            join public.patients as patient on patient.id = report.patient_id
            left join public.lab_report_items as report_item on report_item.report_id = report.id
            left join public.lab_order_items as order_item on order_item.id = report_item.order_item_id
            left join public.lab_tests as test on test.id = order_item.lab_test_id
            group by report.id, patient.full_name, patient.patient_code, visit.visit_code
            order by report.uploaded_at desc
            limit 50
            """
        ),
    ).mappings().all()
    return [LabReportSummary.model_validate(dict(row)) for row in rows]


@router.get("/reports/{report_id}/download-url", response_model=SignedReportURL)
def get_lab_report_download_url(
    report_id: UUID,
    _profile: lab_profile,
    db: database_session,
) -> SignedReportURL:
    report = db.execute(
        text(
            """
            select report.file_path
            from public.lab_reports as report
            where report.id = :report_id
            """
        ),
        {"report_id": report_id},
    ).mappings().one_or_none()
    if report is None:
        raise APIError(404, "REPORT_NOT_FOUND", "Report not found.")
    return SignedReportURL(
        url=create_signed_url(str(report["file_path"])),
        expires_in_seconds=SIGNED_URL_TTL_SECONDS,
    )
