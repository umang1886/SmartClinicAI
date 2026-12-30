import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError
from app.services.communications import send_sms_message, send_whatsapp_message
from app.services.laboratory import mask_phone

logger = logging.getLogger(__name__)
INDIA_TIME = ZoneInfo("Asia/Kolkata")

def deliver_verification_otp(
    db: Session,
    patient_id: UUID,
    phone: str,
    code: str,
    purpose: Literal["lab", "pharmacy"],
) -> None:
    settings = get_settings()
    masked_phone = mask_phone(phone)
    if settings.verification_otp_channel == "patient_portal":
        return
    if settings.verification_otp_channel == "terminal":
        if settings.app_env not in {"development", "test"}:
            raise APIError(
                503,
                "TERMINAL_OTP_DISABLED",
                "Terminal verification codes are disabled outside development and test.",
            )
        logger.warning("Terminal %s verification OTP to %s: code %s", purpose, masked_phone, code)
        return
    if settings.verification_otp_channel == "sms":
        if settings.sms_provider == "mock":
            if settings.app_env not in {"development", "test"}:
                raise APIError(503, "SMS_MOCK_DISABLED", "Mock SMS is disabled outside development and test.")
            logger.warning("Mock %s verification SMS to %s: code %s", purpose, masked_phone, code)
            delivery_mode = "mock"
            provider_message_id = None
        elif settings.sms_provider == "twilio":
            provider_message_id = send_sms_message(
                phone,
                f"Your SmartClinic verification code is {code}. It expires in 5 minutes. Do not share it.",
            )
            delivery_mode = "twilio_sms"
        else:
            raise APIError(503, "SMS_PROVIDER_INVALID", "Configure SMS_PROVIDER as mock or twilio.")
        channel = "sms"
    elif settings.verification_otp_channel == "whatsapp":
        if settings.whatsapp_provider == "mock":
            if settings.app_env not in {"development", "test"}:
                raise APIError(
                    503,
                    "WHATSAPP_MOCK_DISABLED",
                    "Mock WhatsApp is disabled outside development and test.",
                )
            logger.warning("Mock %s verification WhatsApp to %s: code %s", purpose, masked_phone, code)
            delivery_mode = "mock"
            provider_message_id = None
        elif settings.whatsapp_provider == "twilio":
            template_sid = settings.twilio_whatsapp_verification_template_sid
            if not template_sid:
                raise APIError(
                    503,
                    "WHATSAPP_VERIFICATION_TEMPLATE_UNAVAILABLE",
                    "Configure an approved Twilio WhatsApp authentication template for verification codes.",
                )
            provider_message_id = send_whatsapp_message(
                phone,
                "",
                template=f"{purpose}_visit_verification",
                content_sid=template_sid,
                content_variables={"1": code},
            )
            delivery_mode = "twilio_whatsapp"
        else:
            raise APIError(503, "WHATSAPP_PROVIDER_INVALID", "Configure WHATSAPP_PROVIDER as mock or twilio.")
        channel = "whatsapp"
    else:
        raise APIError(
            503,
            "VERIFICATION_OTP_CHANNEL_INVALID",
            "Set VERIFICATION_OTP_CHANNEL to sms, whatsapp, or terminal.",
        )
    db.execute(
        text(
            """
            insert into public.notifications (patient_id, channel, template, status, payload)
            values (:patient_id, :channel, :template, 'sent', cast(:payload as jsonb))
            """
        ),
        {
            "patient_id": patient_id,
            "channel": channel,
            "template": f"{purpose}_visit_verification",
            "payload": json.dumps(
                {
                    "masked_phone": masked_phone,
                    "delivery_mode": delivery_mode,
                    "provider_message_id": provider_message_id,
                }
            ),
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
            on conflict (idempotency_key) where idempotency_key is not null do nothing
            """
        ),
        {
            "idempotency_key": f"notification:{notification_id}",
            "notification_id": notification_id,
        },
    )
    return True


def _queue_appointment_notification(
    db: Session,
    appointment_id: UUID,
    template: str,
    idempotency_key: str,
    starts_at: datetime,
    run_at: datetime,
    patient_id: UUID,
) -> None:
    notification_id = db.execute(
        text(
            """
            insert into public.notifications (
                patient_id, channel, template, status, payload, idempotency_key
            )
            values (
                :patient_id,
                'whatsapp',
                :template,
                'queued',
                cast(:payload as jsonb),
                :idempotency_key
            )
            on conflict (idempotency_key) where idempotency_key is not null do update
            set status = 'queued',
                payload = excluded.payload,
                provider_message_id = null,
                sent_at = null,
                updated_at = now()
            where public.notifications.status = 'cancelled'
            returning id
            """
        ),
        {
            "patient_id": patient_id,
            "template": template,
            "payload": json.dumps(
                {
                    "appointment_id": str(appointment_id),
                    "starts_at": starts_at.astimezone(timezone.utc).isoformat(),
                }
            ),
            "idempotency_key": idempotency_key,
        },
    ).scalar_one_or_none()
    if notification_id is None:
        return
    db.execute(
        text(
            """
            insert into public.jobs (idempotency_key, type, payload, run_at)
            values (
                :idempotency_key,
                'notification_delivery',
                jsonb_build_object('notification_id', :notification_id),
                :run_at
            )
            on conflict (idempotency_key) do update
            set status = 'pending', attempts = 0, last_error = null,
                completed_at = null, run_at = excluded.run_at, updated_at = now()
            where public.jobs.status in ('cancelled', 'failed')
            """
        ),
        {
            "idempotency_key": f"notification:{notification_id}",
            "notification_id": notification_id,
            "run_at": run_at,
        },
    )


def cancel_appointment_notifications(
    db: Session,
    appointment_id: UUID,
    *,
    reminders_only: bool = False,
) -> None:
    template_filter = (
        "template = 'appointment_reminder'"
        if reminders_only
        else "template in ('appointment_confirmation', 'appointment_reminder')"
    )
    db.execute(
        text(
            f"""
            with cancelled_notifications as (
                update public.notifications
                set status = 'cancelled', updated_at = now()
                where channel = 'whatsapp'
                  and {template_filter}
                  and payload->>'appointment_id' = :appointment_id
                  and status = 'queued'
                returning id
            )
            update public.jobs
            set status = 'cancelled', updated_at = now()
            where type = 'notification_delivery'
              and status = 'pending'
              and payload->>'notification_id' in (
                  select id::text from cancelled_notifications
              )
            """
        ),
        {"appointment_id": str(appointment_id)},
    )


def schedule_appointment_notifications(
    db: Session,
    appointment_id: UUID,
    *,
    now: datetime | None = None,
) -> None:
    cancel_appointment_notifications(db, appointment_id, reminders_only=True)
    appointment = db.execute(
        text(
            """
            select appointment.patient_id, appointment.starts_at, appointment.status,
                   patient.consent_whatsapp
            from public.appointments as appointment
            join public.patients as patient on patient.id = appointment.patient_id
            where appointment.id = :appointment_id
            """
        ),
        {"appointment_id": appointment_id},
    ).mappings().one_or_none()
    if appointment is None or appointment["status"] != "confirmed" or not appointment["consent_whatsapp"]:
        return

    starts_at = appointment["starts_at"]
    if starts_at.tzinfo is None or starts_at.utcoffset() is None:
        raise ValueError("Appointment start time must include a timezone.")
    starts_at_utc = starts_at.astimezone(timezone.utc)
    starts_at_india = starts_at_utc.astimezone(INDIA_TIME)
    current_time = (now or datetime.now(INDIA_TIME)).astimezone(INDIA_TIME)
    patient_id = appointment["patient_id"]
    _queue_appointment_notification(
        db,
        appointment_id,
        "appointment_confirmation",
        f"appointment-confirmation:{appointment_id}",
        starts_at_utc,
        current_time,
        patient_id,
    )

    reminder_at = starts_at_india - timedelta(hours=2)
    if reminder_at > current_time:
        reminder_key_time = starts_at_utc.strftime("%Y%m%dT%H%M%SZ")
        _queue_appointment_notification(
            db,
            appointment_id,
            "appointment_reminder",
            f"appointment-reminder:{appointment_id}:{reminder_key_time}",
            starts_at_utc,
            reminder_at,
            patient_id,
        )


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
