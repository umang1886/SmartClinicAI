from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import APIError


def recompute_visit_status(db: Session, visit_id: UUID) -> str:
    visit = db.execute(
        text(
            """
            select visit.status, consultation.completed_at
            from public.visits as visit
            left join public.consultations as consultation on consultation.visit_id = visit.id
            where visit.id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if visit is None:
        raise APIError(404, "VISIT_NOT_FOUND", "Visit not found.")
    if visit["completed_at"] is None:
        return visit["status"]

    pending_lab = db.execute(
        text(
            """
            select 1
            from public.lab_order_items as order_item
            where order_item.visit_id = :visit_id
              and (
                  order_item.status in ('ordered', 'sample_collected', 'in_progress')
                  or (
                      order_item.status = 'completed'
                      and not exists (
                          select 1
                          from public.lab_report_items as report_item
                          join public.lab_reports as report on report.id = report_item.report_id
                          where report_item.order_item_id = order_item.id
                            and report.visit_id = order_item.visit_id
                      )
                  )
              )
            limit 1
            """
        ),
        {"visit_id": visit_id},
    ).scalar_one_or_none()
    if pending_lab:
        status = "lab_pending"
    else:
        pending_prescription = db.execute(
            text(
                """
                select 1
                from public.prescriptions as prescription
                join public.prescription_items as item
                  on item.prescription_id = prescription.id
                where prescription.visit_id = :visit_id and item.status = 'pending'
                limit 1
                """
            ),
            {"visit_id": visit_id},
        ).scalar_one_or_none()
        status = "pharmacy_pending" if pending_prescription else "ready_for_billing"

    db.execute(
        text("update public.visits set status = :status where id = :visit_id"),
        {"status": status, "visit_id": visit_id},
    )
    return status
