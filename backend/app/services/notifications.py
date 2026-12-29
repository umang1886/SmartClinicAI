import json
import logging
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError
from app.services.laboratory import mask_phone

logger = logging.getLogger(__name__)
INDIA_TIME = ZoneInfo("Asia/Kolkata")

def deliver_mock_verification_otp(
    db: Session,
    patient_id: UUID,
    phone: str,
    code: str,
    purpose: Literal["lab", "pharmacy"],
) -> None:
    settings = get_settings()
    if settings.sms_provider != "mock" or settings.app_env not in {"development", "test"}:
        raise APIError(503, "SMS_UNAVAILABLE", "A non-production SMS provider is required for verification.")
    masked_phone = mask_phone(phone)
    logger.warning("Mock %s verification SMS to %s: code %s", purpose, masked_phone, code)
    db.execute(
        text(
            """
            insert into public.notifications (patient_id, channel, template, status, payload)
            values (:patient_id, 'sms', :template, 'sent', cast(:payload as jsonb))
            """
        ),
        {
            "patient_id": patient_id,
            "template": f"{purpose}_visit_verification",
            "payload": json.dumps({"masked_phone": masked_phone, "delivery_mode": "mock"}),
        },
    )


def queue_lab_report_notification(
    db: Session,
    patient_id: UUID,
    report_id: UUID,
    visit_code: str,
) -> bool:
    consent = db.execute(
        text("select consent_whatsapp from public.patients where id = :patient_id"),
        {"patient_id": patient_id},
    ).scalar_one_or_none()
    if not consent:
        return False
    notification_id = db.execute(
        text(
            """
            insert into public.notifications (
                patient_id, channel, template, status, payload, idempotency_key
            )
            values (
                :patient_id,
                'whatsapp',
                'lab_report_ready',
                'queued',
                cast(:payload as jsonb),
                :idempotency_key
            )
            returning id
            """
        ),
        {
            "patient_id": patient_id,
            "idempotency_key": f"lab-report:{report_id}",
            "payload": json.dumps(
                {
                    "report_id": str(report_id),
                    "visit_code": visit_code,
                    "portal_path": "/patient/reports",
                }
            ),
        },
    ).scalar_one()
    db.execute(
        text(
            """
            insert into public.jobs (idempotency_key, type, payload, run_at)
            values (
                :idempotency_key,
                'notification_delivery',
                jsonb_build_object('notification_id', :notification_id),
                now()
            )
            on conflict (idempotency_key) do nothing
            """
        ),
        {
            "idempotency_key": f"notification:{notification_id}",
            "notification_id": notification_id,
        },
    )
    return True


def schedule_follow_up_reminder(
    db: Session,
    visit_id: UUID,
    follow_up_date: date | None,
    *,
    now: datetime | None = None,
) -> None:
    db.execute(
        text(
            """
            update public.jobs
            set status = 'cancelled'
            where type = 'follow_up_reminder'
              and payload->>'visit_id' = :visit_id
              and status = 'pending'
            """
        ),
        {"visit_id": str(visit_id)},
    )
    if follow_up_date is None:
        return
    current_time = (now or datetime.now(INDIA_TIME)).astimezone(INDIA_TIME)
    if follow_up_date <= current_time.date() + timedelta(days=0):
        return
    scheduled = datetime.combine(follow_up_date - timedelta(days=1), time(9), INDIA_TIME)
    if scheduled <= current_time:
        if current_time.hour >= 20:
            return
        scheduled = current_time
    idempotency_key = f"follow-up:{visit_id}:{follow_up_date.isoformat()}"
    db.execute(
        text(
            """
            insert into public.jobs (idempotency_key, type, payload, run_at)
            values (
                :idempotency_key,
                'follow_up_reminder',
                cast(:payload as jsonb),
                :run_at
            )
            on conflict (idempotency_key) do update
            set status = 'pending', attempts = 0, last_error = null,
                run_at = excluded.run_at, updated_at = now()
            where public.jobs.status in ('cancelled', 'failed')
            """
        ),
        {
            "idempotency_key": idempotency_key,
            "payload": json.dumps(
                {"visit_id": str(visit_id), "follow_up_date": follow_up_date.isoformat()}
            ),
            "run_at": scheduled,
        },
    )
