import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError
from app.services.appointments import INDIA_TIME
from app.services.communications import public_webhook_url, send_whatsapp_message, start_outbound_call

logger = logging.getLogger(__name__)


def _payload(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}


def _finish_job(db: Session, job_id: UUID) -> None:
    db.execute(
        text(
            """
            update public.jobs
            set status = 'completed', completed_at = now(), last_error = null, updated_at = now()
            where id = :job_id
            """
        ),
        {"job_id": job_id},
    )
    db.commit()


def _fail_job(db: Session, job_id: UUID, code: str) -> None:
    db.execute(
        text(
            """
            update public.jobs
            set status = 'failed', last_error = :error, updated_at = now()
            where id = :job_id
            """
        ),
        {"job_id": job_id, "error": code[:120]},
    )
    db.commit()


def _cancel_notification(db: Session, notification_id: UUID) -> None:
    db.execute(
        text("update public.notifications set status = 'cancelled', updated_at = now() where id = :id"),
        {"id": notification_id},
    )


def _appointment_template_variables(
    db: Session,
    notification_id: UUID,
    patient_id: UUID,
    details: dict[str, Any],
    template: str,
) -> dict[str, str] | None:
    appointment_id_value = details.get("appointment_id")
    if not appointment_id_value:
        raise APIError(422, "JOB_PAYLOAD_INVALID", "Appointment notification is missing its appointment id.")
    try:
        appointment_id = UUID(str(appointment_id_value))
    except ValueError as error:
        raise APIError(422, "JOB_PAYLOAD_INVALID", "Appointment notification has an invalid appointment id.") from error
    appointment = db.execute(
        text(
            """
            select appointment.status, appointment.starts_at,
                   patient.full_name as patient_name, patient.consent_whatsapp,
                   doctor_profile.full_name as doctor_name
            from public.appointments as appointment
            join public.patients as patient on patient.id = appointment.patient_id
            join public.doctors as doctor on doctor.id = appointment.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = doctor.user_id
            where appointment.id = :appointment_id
              and appointment.patient_id = :patient_id
            for update of appointment
            """
        ),
        {"appointment_id": appointment_id, "patient_id": patient_id},
    ).mappings().one_or_none()
    if (
        appointment is None
        or appointment["status"] != "confirmed"
        or not appointment["consent_whatsapp"]
    ):
        _cancel_notification(db, notification_id)
        return None

    starts_at = appointment["starts_at"]
    if starts_at.tzinfo is None or starts_at.utcoffset() is None:
        raise APIError(422, "APPOINTMENT_TIME_INVALID", "Appointment time must include a timezone.")
    starts_at_utc = starts_at.astimezone(timezone.utc)
    if template == "appointment_reminder":
        scheduled_start = details.get("starts_at")
        if not isinstance(scheduled_start, str):
            raise APIError(422, "JOB_PAYLOAD_INVALID", "Appointment reminder is missing its scheduled time.")
        try:
            expected_start = datetime.fromisoformat(scheduled_start).astimezone(timezone.utc)
        except ValueError as error:
            raise APIError(422, "JOB_PAYLOAD_INVALID", "Appointment reminder has an invalid scheduled time.") from error
        if expected_start != starts_at_utc:
            _cancel_notification(db, notification_id)
            return None

    starts_at_india = starts_at_utc.astimezone(INDIA_TIME)
    time_text = f"{starts_at_india.strftime('%I:%M %p').lstrip('0')} IST"
    return {
        "1": f"{starts_at_india.day} {starts_at_india.strftime('%B %Y')}",
        "2": (
            f"{time_text}. Patient: {appointment['patient_name']}. "
            f"Doctor: Dr. {appointment['doctor_name']}"
        ),
    }


def _dispatch_notification(db: Session, payload: dict[str, Any]) -> None:
    notification_id = payload.get("notification_id")
    if not notification_id:
        raise APIError(422, "JOB_PAYLOAD_INVALID", "Notification job is missing its notification id.")
    row = db.execute(
        text(
            """
            select notification.id, notification.patient_id, notification.template,
                   notification.payload, notification.status,
                   patient.phone, patient.consent_whatsapp
            from public.notifications as notification
            left join public.patients as patient on patient.id = notification.patient_id
            where notification.id = :notification_id
            for update of notification
            """
        ),
        {"notification_id": UUID(str(notification_id))},
    ).mappings().one_or_none()
    if row is None:
        raise APIError(404, "NOTIFICATION_NOT_FOUND", "The queued notification no longer exists.")
    if row["status"] in {"sent", "delivered", "cancelled", "failed"}:
        return
    details = _payload(row["payload"])
    if not row["consent_whatsapp"]:
        db.execute(
            text("update public.notifications set status = 'failed' where id = :id"),
            {"id": row["id"]},
        )
        return
    if row["template"] == "lab_report_ready":
        portal_url = f"{get_settings().frontend_url.rstrip('/')}/patient/reports"
        body = f"A new lab report is available in your SmartClinic patient portal: {portal_url}"
    elif row["template"] == "follow_up_reminder":
        portal_url = f"{get_settings().frontend_url.rstrip('/')}/patient/appointments"
        body = (
            f"Reminder: your SmartClinic follow-up is on "
            f"{details.get('follow_up_date', 'the scheduled date')}. View details: {portal_url}"
        )
    elif row["template"] == "voice_booking_portal_link":
        portal_url = f"{get_settings().frontend_url.rstrip('/')}/patient/appointments"
        body = f"You can book or manage your appointment in the SmartClinic patient portal: {portal_url}"
    elif row["template"] in {"appointment_confirmation", "appointment_reminder"}:
        content_variables = _appointment_template_variables(
            db,
            row["id"],
            row["patient_id"],
            details,
            str(row["template"]),
        )
        if content_variables is None:
            return
        settings = get_settings()
        if not settings.twilio_whatsapp_appointment_template_sid:
            raise APIError(
                503,
                "WHATSAPP_TEMPLATE_UNAVAILABLE",
                "The Twilio appointment message template is not configured.",
            )
        provider_id = send_whatsapp_message(
            str(row["phone"]),
            "",
            template=str(row["template"]),
            content_sid=settings.twilio_whatsapp_appointment_template_sid,
            content_variables=content_variables,
        )
        db.execute(
            text(
                """
                update public.notifications
                set status = 'sent', provider_message_id = :provider_id, sent_at = now()
                where id = :notification_id
                """
            ),
            {"provider_id": provider_id, "notification_id": row["id"]},
        )
        return
    else:
        raise APIError(422, "NOTIFICATION_TEMPLATE_UNSUPPORTED", "This notification template is not configured.")
    provider_id = send_whatsapp_message(
        str(row["phone"]),
        body,
        template=str(row["template"]),
    )
    db.execute(
        text(
            """
            update public.notifications
            set status = 'sent', provider_message_id = :provider_id, sent_at = now()
            where id = :notification_id
            """
        ),
        {"provider_id": provider_id, "notification_id": row["id"]},
    )


def _queue_follow_up_whatsapp(db: Session, visit_id: UUID, follow_up_date: str, patient_id: UUID) -> None:
    notification_id = db.execute(
        text(
            """
            insert into public.notifications (
                patient_id, channel, template, status, payload, idempotency_key
            )
            values (
                :patient_id,
                'whatsapp',
                'follow_up_reminder',
                'queued',
                cast(:payload as jsonb),
                :notification_key
            )
            on conflict (idempotency_key) where idempotency_key is not null do update
            set idempotency_key = excluded.idempotency_key
            returning id
            """
        ),
        {
            "patient_id": patient_id,
            "notification_key": f"follow-up-wa:{visit_id}:{follow_up_date}",
            "payload": json.dumps({"visit_id": str(visit_id), "follow_up_date": follow_up_date}),
        },
    ).scalar_one()
    db.execute(
        text(
            """
            insert into public.jobs (idempotency_key, type, payload, run_at)
            values (
                :idempotency_key, 'notification_delivery',
                jsonb_build_object('notification_id', :notification_id), now()
            )
            on conflict (idempotency_key) do nothing
            """
        ),
        {
            "idempotency_key": f"follow-up-wa:{visit_id}:{follow_up_date}",
            "notification_id": notification_id,
        },
    )


def _dispatch_follow_up_reminder(db: Session, payload: dict[str, Any], attempt: int = 1) -> None:
    visit_id = UUID(str(payload.get("visit_id", "")))
    row = db.execute(
        text(
            """
            select visit.id, visit.patient_id, visit.follow_up_date,
                   patient.phone, patient.consent_calls, patient.consent_whatsapp
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            where visit.id = :visit_id and visit.status <> 'cancelled'
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if row is None or row["follow_up_date"] is None:
        return
    follow_up_date = row["follow_up_date"].isoformat()
    if row["consent_calls"]:
        if get_settings().voice_provider == "twilio":
            webhook = public_webhook_url("webhooks/twilio/voice")
            callback = public_webhook_url("webhooks/twilio/status")
        else:
            webhook = ""
            callback = ""
        session_id = db.execute(
            text(
                """
                insert into public.call_logs (patient_id, direction, status, session_data)
                values (
                    :patient_id, 'outbound', 'requested',
                    cast(:session_data as jsonb)
                )
                returning id
                """
            ),
            {
                "patient_id": row["patient_id"],
                "session_data": json.dumps(
                    {
                        "kind": "follow_up_reminder",
                        "visit_id": str(visit_id),
                        "follow_up_date": follow_up_date,
                        "attempt": attempt,
                    }
                ),
            },
        ).scalar_one()
        db.commit()
        if get_settings().voice_provider == "twilio":
            webhook = f"{webhook}?session_id={session_id}"
            callback = f"{callback}?session_id={session_id}"
        provider_call_id = start_outbound_call(str(row["phone"]), webhook, callback)
        db.execute(
            text(
                """
                update public.call_logs
                set provider_call_id = :provider_call_id,
                    status = case when :is_mock then 'mock' else 'requested' end
                where id = :session_id
                """
            ),
            {
                "provider_call_id": provider_call_id,
                "is_mock": provider_call_id.startswith("mock-"),
                "session_id": session_id,
            },
        )
        db.commit()
        return
    if row["consent_whatsapp"]:
        _queue_follow_up_whatsapp(db, visit_id, follow_up_date, row["patient_id"])


def dispatch_job(db: Session, job: dict[str, Any]) -> bool:
    job_id = UUID(str(job["id"]))
    payload = _payload(job["payload"])
    job_type = str(job["type"])
    try:
        if job_type == "notification_delivery":
            _dispatch_notification(db, payload)
        elif job_type in {"follow_up_reminder", "follow_up_retry"}:
            _dispatch_follow_up_reminder(db, payload, int(payload.get("attempt", 1)))
        else:
            _fail_job(db, job_id, "JOB_TYPE_UNSUPPORTED")
            return False
    except APIError as error:
        _fail_job(db, job_id, str(error.detail.get("code", "JOB_FAILED")))
        if job_type == "notification_delivery" and payload.get("notification_id"):
            db.execute(
                text("update public.notifications set status = 'failed' where id = :notification_id and status = 'queued'"),
                {"notification_id": payload["notification_id"]},
            )
            db.commit()
        logger.warning("Job %s failed with code %s.", job_id, error.detail.get("code", "JOB_FAILED"))
        return False
    _finish_job(db, job_id)
    return True


def run_due_jobs(db: Session, limit: int = 25) -> dict[str, int]:
    db.execute(
        text(
            """
            update public.jobs
            set status = 'pending', updated_at = now()
            where status = 'running' and updated_at < now() - interval '10 minutes'
            """
        )
    )
    jobs = db.execute(
        text(
            """
            with due as (
                select id
                from public.jobs
                where status = 'pending' and run_at <= now()
                order by run_at, created_at
                for update skip locked
                limit :limit
            )
            update public.jobs as job
            set status = 'running', attempts = attempts + 1, updated_at = now()
            from due
            where job.id = due.id
            returning job.id, job.type, job.payload
            """
        ),
        {"limit": max(1, min(limit, 100))},
    ).mappings().all()
    db.commit()
    counts = {"claimed": len(jobs), "completed": 0, "failed": 0}
    for row in jobs:
        if dispatch_job(db, dict(row)):
            counts["completed"] += 1
        else:
            counts["failed"] += 1
    return counts


def schedule_reminder_retry(
    db: Session,
    session_id: UUID,
    status: str,
    *,
    now: datetime | None = None,
) -> None:
    if status not in {"no-answer", "busy", "failed", "canceled"}:
        return
    row = db.execute(
        text(
            """
            select call.patient_id, call.session_data, patient.consent_calls, patient.consent_whatsapp
            from public.call_logs as call
            left join public.patients as patient on patient.id = call.patient_id
            where call.id = :session_id
            for update of call
            """
        ),
        {"session_id": session_id},
    ).mappings().one_or_none()
    if row is None:
        return
    state = _payload(row["session_data"])
    if state.get("kind") != "follow_up_reminder":
        return
    attempt = int(state.get("attempt", 1))
    visit_id = UUID(str(state["visit_id"]))
    follow_up_date = str(state["follow_up_date"])
    if not row["consent_calls"]:
        if row["consent_whatsapp"]:
            _queue_follow_up_whatsapp(db, visit_id, follow_up_date, row["patient_id"])
    elif attempt < 2:
        run_at = (now or datetime.now(timezone.utc)) + timedelta(minutes=30)
        db.execute(
            text(
                """
                insert into public.jobs (idempotency_key, type, payload, run_at)
                values (:key, 'follow_up_retry', cast(:payload as jsonb), :run_at)
                on conflict (idempotency_key) do nothing
                """
            ),
            {
                "key": f"follow-up-retry:{session_id}",
                "payload": json.dumps(
                    {
                        "visit_id": str(visit_id),
                        "follow_up_date": follow_up_date,
                        "attempt": attempt + 1,
                    }
                ),
                "run_at": run_at,
            },
        )
    else:
        if row["consent_whatsapp"]:
            _queue_follow_up_whatsapp(db, visit_id, follow_up_date, row["patient_id"])
    db.commit()
