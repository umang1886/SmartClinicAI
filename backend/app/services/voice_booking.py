import json
import logging
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError
from app.services.appointments import INDIA_TIME, appointment_conflict, available_slots, validate_slot
from app.services.communications import parse_voice_utterance, send_whatsapp_message

logger = logging.getLogger(__name__)

def _say(message: str) -> str:
    response = ET.Element("Response")
    ET.SubElement(response, "Say", {"language": "en-IN"}).text = message
    ET.SubElement(response, "Hangup")
    return ET.tostring(response, encoding="unicode")


def _gather(message: str, action_url: str) -> str:
    response = ET.Element("Response")
    gather = ET.SubElement(
        response,
        "Gather",
        {
            "action": action_url,
            "input": "speech",
            "language": "en-IN",
            "method": "POST",
            "speechTimeout": "auto",
            "timeout": "5",
            "actionOnEmptyResult": "true",
        },
    )
    ET.SubElement(gather, "Say", {"language": "en-IN"}).text = message
    ET.SubElement(response, "Say", {"language": "en-IN"}).text = (
        "I did not hear a response. Please use the SmartClinic patient portal. Goodbye."
    )
    return ET.tostring(response, encoding="unicode")


def _save_session(db: Session, session_id: UUID, state: dict[str, Any], status: str | None = None) -> None:
    db.execute(
        text(
            """
            update public.call_logs
            set session_data = cast(:session_data as jsonb),
                status = coalesce(:status, status)
            where id = :session_id
            """
        ),
        {
            "session_data": json.dumps(state),
            "status": status,
            "session_id": session_id,
        },
    )


def _offer_portal_if_consented(db: Session, patient_id: UUID) -> None:
    patient = db.execute(
        text("select phone, consent_whatsapp from public.patients where id = :patient_id"),
        {"patient_id": patient_id},
    ).mappings().one_or_none()
    if patient is None or not patient["consent_whatsapp"]:
        return
    portal_url = f"{get_settings().frontend_url.rstrip('/')}/patient/appointments"
    send_whatsapp_message(
        str(patient["phone"]),
        f"You can book or manage your appointment in the SmartClinic patient portal: {portal_url}",
        template="voice_booking_portal_link",
    )


def _find_doctors(db: Session, doctor_name: str | None, speciality: str | None) -> list[dict[str, Any]]:
    if doctor_name:
        rows = db.execute(
            text(
                """
                select d.id, profile.full_name, d.speciality
                from public.doctors as d
                join public.profiles as profile on profile.id = d.user_id
                where profile.is_active = true
                  and lower(profile.full_name) like lower(:doctor_name)
                order by profile.full_name
                limit 5
                """
            ),
            {"doctor_name": f"%{doctor_name.strip()}%"},
        ).mappings().all()
        if rows:
            return [dict(row) for row in rows]
    if speciality:
        rows = db.execute(
            text(
                """
                select d.id, profile.full_name, d.speciality
                from public.doctors as d
                join public.profiles as profile on profile.id = d.user_id
                where profile.is_active = true
                  and lower(d.speciality) like lower(:speciality)
                order by profile.full_name
                limit 5
                """
            ),
            {"speciality": f"%{speciality.strip()}%"},
        ).mappings().all()
        return [dict(row) for row in rows]
    return []


def _retry_or_end(
    db: Session,
    session_id: UUID,
    patient_id: UUID,
    state: dict[str, Any],
    action_url: str,
    message: str,
) -> str:
    attempts = int(state.get("attempts", 0)) + 1
    if attempts >= 2:
        _save_session(db, session_id, state, "fallback")
        _offer_portal_if_consented(db, patient_id)
        db.commit()
        return _say("Sorry, I could not confirm the details. Please use the SmartClinic patient portal. Goodbye.")
    state["attempts"] = attempts
    _save_session(db, session_id, state)
    db.commit()
    return _gather(message, action_url)


def handle_booking_voice_turn(
    db: Session,
    session_id: UUID,
    speech: str,
    action_url: str,
) -> str:
    row = db.execute(
        text(
            """
            select call.patient_id, call.status, call.session_data, patient.consent_calls
            from public.call_logs as call
            join public.patients as patient on patient.id = call.patient_id
            where call.id = :session_id and call.direction = 'outbound'
            for update of call
            """
        ),
        {"session_id": session_id},
    ).mappings().one_or_none()
    if row is None:
        return _say("This booking session is no longer available. Please use the patient portal.")
    patient_id = row["patient_id"]
    if patient_id is None:
        db.rollback()
        return _say("This booking session is no longer available. Please use the patient portal.")
    if not row["consent_calls"]:
        _save_session(db, session_id, _state_dict(row["session_data"]), "fallback")
        db.commit()
        return _say("Your permission for appointment calls is no longer active. Goodbye.")
    if row["status"] in {"completed", "fallback", "failed"}:
        db.commit()
        return _say("This booking session has ended. Please use the patient portal.")
    state = _state_dict(row["session_data"])
    if state.get("kind") == "follow_up_reminder":
        db.commit()
        return _say("This is a reminder from SmartClinic about your upcoming follow-up visit. Goodbye.")
    if not speech.strip() and not state.get("started"):
        state["started"] = True
        _save_session(db, session_id, state, "in_progress")
        db.commit()
        return _gather(
            "Welcome to SmartClinic appointment booking. Which doctor or speciality would you like?",
            action_url,
        )
    try:
        intent = parse_voice_utterance(speech)
    except APIError as error:
        logger.warning("Voice booking parser failed with code %s.", error.detail.get("code", "VOICE_ERROR"))
        db.rollback()
        return _say("Automated booking is temporarily unavailable. Please use the patient portal. Goodbye.")

    step = state.get("step", "doctor")
    state["attempts"] = 0
    if step == "doctor":
        candidates = _find_doctors(db, intent.doctor_name, intent.speciality)
        if not candidates:
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                "I could not find that doctor or speciality. Please say the doctor name or speciality.",
            )
        if len(candidates) > 1:
            state["step"] = "doctor_choice"
            state["doctor_choices"] = [
                {"id": str(candidate["id"]), "name": candidate["full_name"], "speciality": candidate["speciality"]}
                for candidate in candidates[:3]
            ]
            prompt = "I found " + ", ".join(
                f"Dr. {candidate['full_name']}" for candidate in candidates[:3]
            ) + ". Please say the name of the doctor you want."
            _save_session(db, session_id, state)
            db.commit()
            return _gather(prompt, action_url)
        state["doctor_id"] = str(candidates[0]["id"])
        state["doctor_name"] = str(candidates[0]["full_name"])
        state["step"] = "date"
        _save_session(db, session_id, state)
        db.commit()
        return _gather(f"Booking with Dr. {state['doctor_name']}. What date would you prefer?", action_url)

    if step == "doctor_choice":
        name = (intent.doctor_name or "").casefold()
        choices = state.get("doctor_choices", [])
        selected = next(
            (candidate for candidate in choices if candidate["name"].casefold() in name or name in candidate["name"].casefold()),
            None,
        )
        if selected is None:
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                "Please say one of the doctor names I listed.",
            )
        state["doctor_id"] = selected["id"]
        state["doctor_name"] = selected["name"]
        state.pop("doctor_choices", None)
        state["step"] = "date"
        _save_session(db, session_id, state)
        db.commit()
        return _gather(f"Booking with Dr. {state['doctor_name']}. What date would you prefer?", action_url)

    if step == "date":
        selected_date = intent.appointment_date
        if selected_date is None or selected_date < datetime.now(INDIA_TIME).date():
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                "Please say a future date for your appointment.",
            )
        doctor_id = UUID(state["doctor_id"])
        slots = available_slots(db, doctor_id, selected_date)
        if not slots:
            state["attempts"] = 0
            _save_session(db, session_id, state)
            db.commit()
            return _gather("There are no available times on that date. Please choose another date.", action_url)
        state["appointment_date"] = selected_date.isoformat()
        state["slots"] = [
            {"starts_at": slot["starts_at"].isoformat(), "label": slot["label"]}
            for slot in slots[:3]
        ]
        state["step"] = "slot"
        _save_session(db, session_id, state)
        db.commit()
        choices_text = "; ".join(f"option {index + 1}, {slot['label']}" for index, slot in enumerate(state["slots"]))
        return _gather(f"Available times are {choices_text}. Please choose option 1, 2, or 3.", action_url)

    if step == "slot":
        slots = state.get("slots", [])
        choice = intent.slot_choice
        if choice is None or choice > len(slots):
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                "Please choose one of the available options by saying its number.",
            )
        selected_slot = slots[choice - 1]
        state["selected_slot"] = selected_slot
        state["step"] = "confirm"
        _save_session(db, session_id, state)
        db.commit()
        return _gather(
            f"You chose {selected_slot['label']} on {state['appointment_date']}. "
            "Should I book this appointment? Please say yes or no.",
            action_url,
        )

    if step == "confirm":
        if intent.confirmation == "no":
            _save_session(db, session_id, state, "completed")
            db.commit()
            return _say("No appointment was booked. Goodbye.")
        if intent.confirmation != "yes":
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                "Please clearly say yes to book this appointment, or no to cancel.",
            )
        selected_slot = state["selected_slot"]
        try:
            starts_at = validate_slot(
                db,
                UUID(state["doctor_id"]),
                datetime.fromisoformat(selected_slot["starts_at"]),
            )
            appointment_id = db.execute(
                text(
                    """
                    insert into public.appointments (patient_id, doctor_id, starts_at, reason, source)
                    values (:patient_id, :doctor_id, :starts_at, 'Booked by voice assistant', 'ai_call')
                    returning id
                    """
                ),
                {
                    "patient_id": patient_id,
                    "doctor_id": UUID(state["doctor_id"]),
                    "starts_at": starts_at,
                },
            ).scalar_one()
        except APIError as error:
            if error.detail.get("code") not in {"SLOT_FULL", "SLOT_TAKEN", "SLOT_UNAVAILABLE", "SLOT_NOT_FOUND"}:
                raise
            db.rollback()
            state["step"] = "date"
            state.pop("slots", None)
            state.pop("selected_slot", None)
            _save_session(db, session_id, state, "in_progress")
            db.commit()
            return _gather("That time is full or no longer available. Please choose another date.", action_url)
        except IntegrityError as error:
            db.rollback()
            if appointment_conflict(error):
                state["step"] = "date"
                state.pop("slots", None)
                state.pop("selected_slot", None)
                _save_session(db, session_id, state, "in_progress")
                db.commit()
                return _gather("That time is full now. Please choose another date.", action_url)
            raise
        state["appointment_id"] = str(appointment_id)
        _save_session(db, session_id, state, "completed")
        db.commit()
        return _say(
            f"Your appointment with Dr. {state['doctor_name']} on "
            f"{state['appointment_date']} at {selected_slot['label']} is booked. Goodbye."
        )

    db.rollback()
    return _say("This booking session cannot continue. Please use the patient portal.")


def _state_dict(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}
