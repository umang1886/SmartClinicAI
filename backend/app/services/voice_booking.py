import json
import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Any, TypedDict
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError
from app.schemas.communications import VoiceUtteranceIntent
from app.services.appointments import INDIA_TIME, appointment_conflict, available_slots, validate_slot
from app.services.communications import parse_voice_utterance, send_whatsapp_message
from app.services.notifications import schedule_appointment_notifications

logger = logging.getLogger(__name__)
MAX_INPUT_ATTEMPTS = 3


class VoiceLanguage(TypedDict):
    locale: str
    voice: str


VOICE_LANGUAGES: dict[str, VoiceLanguage] = {
    "en": {"locale": "en-IN", "voice": "Google.en-IN-Chirp3-HD-Aoede"},
    "hi": {"locale": "hi-IN", "voice": "Google.hi-IN-Chirp3-HD-Aoede"},
    "gu": {"locale": "gu-IN", "voice": "Google.gu-IN-Chirp3-HD-Aoede"},
}

VOICE_SPEECH_MODELS = {
    "en": "experimental_conversations",
    "hi": "experimental_conversations",
}

VOICE_SPEECH_HINTS = {
    "en": ("doctor", "appointment", "tomorrow", "next week", "yes", "no", "one", "two", "three"),
    "hi": ("डॉक्टर", "अपॉइंटमेंट", "कल", "परसों", "हाँ", "जी हाँ", "नहीं", "एक", "दो", "तीन"),
    "gu": ("ડૉક્ટર", "એપોઇન્ટમેન્ટ", "કાલે", "પરમદિવસે", "હા", "ના", "એક", "બે", "ત્રણ"),
}

VOICE_PROMPTS: dict[str, dict[str, str]] = {
    "en": {
        "language_menu": (
            "Welcome to SmartClinic appointment booking. "
            "For English, press 1 or say English. "
            "For Hindi, press 2 or say Hindi. For Gujarati, press 3 or say Gujarati."
        ),
        "language_retry": (
            "Sorry, I didn't get that. For English, press 1 or say English. "
            "For Hindi, press 2 or say Hindi. For Gujarati, press 3 or say Gujarati."
        ),
        "language_failed": "I couldn't hear your language choice. Please call again. Goodbye.",
        "no_input_retry": "I didn't hear that. Please say it again, a little louder and closer to the phone.",
        "welcome": (
            "Hi, this is SmartClinic calling to help with an appointment. "
            "Which doctor would you like to see? You can tell me their name or the kind of doctor you need."
        ),
        "doctor_missing": (
            "Sorry, I didn't catch that. Please tell me the doctor's name, or what kind of doctor you need."
        ),
        "doctors_found": "I found these doctors: {doctors}. Say the doctor's name or press 1, 2, or 3.",
        "doctor_selected": "Of course. I'll look for an appointment with Dr. {doctor}. What date works best for you?",
        "future_date": "I didn't catch a future date. Which date would work best for you?",
        "no_slots": "I don't see an available time on that date. Could we try another date?",
        "slots_found": "I have these times: {choices}. Which one works for you? Say or press option one, two, or three.",
        "slot_choice": "Sorry, I didn't catch which time you wanted. Say or press option one, two, or three.",
        "confirm": (
            "Just to confirm: Dr. {doctor}, {date} at {time}. "
            "Shall I book that for you? Say yes or no, or press 1 for yes and 2 for no."
        ),
        "yes_no": "Say yes to book this appointment or no to cancel, or press 1 for yes and 2 for no.",
        "cancelled": "No problem, I haven't booked it. You can call again when you're ready. Goodbye.",
        "booked": (
            "You're all set! Your appointment with Dr. {doctor} on {date} at {time} is booked. "
            "Thank you for calling SmartClinic. Goodbye."
        ),
        "slot_taken": "I'm sorry, that time was just taken. Let's try another date.",
        "parser_retry": (
            "I'm sorry, I couldn't process that. Please say the doctor's name or the kind of doctor you need once more."
        ),
        "no_input": "I didn't hear a response. Please use the SmartClinic patient portal. Goodbye.",
        "session_ended": "This booking session has ended. Please call again or use the patient portal. Goodbye.",
        "consent_removed": "I no longer have permission to continue this call. Goodbye.",
        "fallback": (
            "I'm sorry, I'm having trouble understanding the details. "
            "Please use the SmartClinic patient portal or call us again. Goodbye."
        ),
    },
    "hi": {
        "language_failed": "माफ़ कीजिए, आपकी भाषा का विकल्प समझ नहीं आया। कृपया दोबारा कॉल करें। नमस्ते।",
        "no_input_retry": "मुझे आपकी आवाज़ सुनाई नहीं दी। कृपया फ़ोन के पास और थोड़ा ज़ोर से फिर से बोलिए।",
        "welcome": (
            "नमस्ते, यह स्मार्टक्लिनिक से कॉल है। "
            "मैं आपकी अपॉइंटमेंट बुक करने में खुशी से मदद करूँगा। "
            "आप किस डॉक्टर से मिलना चाहेंगे? नाम बताइए, या किस तरह के डॉक्टर की ज़रूरत है।"
        ),
        "doctor_missing": (
            "माफ़ कीजिए, मैं समझ नहीं पाया। डॉक्टर का नाम बताइए, या बताइए कि आपको किस तरह का डॉक्टर चाहिए।"
        ),
        "doctors_found": "मुझे ये डॉक्टर मिले: {doctors}। डॉक्टर का नाम कहें या 1, 2 या 3 दबाएँ।",
        "doctor_selected": "बहुत अच्छा। मैं डॉ. {doctor} के साथ अपॉइंटमेंट देखता हूँ। आप किस तारीख को आना चाहेंगे?",
        "future_date": "माफ़ कीजिए, मैं तारीख ठीक से नहीं समझ पाया। आप किस भविष्य की तारीख को आना चाहेंगे?",
        "no_slots": "उस तारीख को अभी कोई समय उपलब्ध नहीं है। क्या आप कोई दूसरी तारीख बताना चाहेंगे?",
        "slots_found": (
            "ये समय उपलब्ध हैं: {choices}। इनमें से कौन-सा समय आपके लिए ठीक रहेगा? "
            "कृपया विकल्प 1, 2 या 3 कहें या दबाएँ।"
        ),
        "slot_choice": "माफ़ कीजिए, समय का विकल्प स्पष्ट नहीं हुआ। कृपया विकल्प 1, 2 या 3 कहें या दबाएँ।",
        "confirm": (
            "एक बार पुष्टि कर लूँ: डॉ. {doctor} के साथ {date} को {time} बजे। "
            "क्या मैं यह अपॉइंटमेंट बुक कर दूँ? हाँ या नहीं कहें, या हाँ के लिए 1 और नहीं के लिए 2 दबाएँ।"
        ),
        "yes_no": "बुक करने के लिए हाँ या रद्द करने के लिए नहीं कहें, या हाँ के लिए 1 और नहीं के लिए 2 दबाएँ।",
        "cancelled": "ठीक है, मैंने अपॉइंटमेंट बुक नहीं की है। जब आप तैयार हों, फिर से कॉल करें। नमस्ते।",
        "booked": (
            "आपकी अपॉइंटमेंट बुक हो गई है। डॉ. {doctor} के साथ {date} को {time} बजे आपकी मुलाकात है। "
            "स्मार्टक्लिनिक में कॉल करने के लिए धन्यवाद। नमस्ते।"
        ),
        "slot_taken": "माफ़ कीजिए, वह समय अभी-अभी भर गया। आइए, कोई दूसरी तारीख देखते हैं।",
        "parser_retry": (
            "माफ़ कीजिए, मैं आपकी बात समझ नहीं पाया। कृपया डॉक्टर का नाम या डॉक्टर का प्रकार एक बार फिर बताइए।"
        ),
        "no_input": "मुझे आपकी आवाज़ सुनाई नहीं दी। कृपया पेशेंट पोर्टल का उपयोग करें। नमस्ते।",
        "session_ended": "यह बुकिंग कॉल समाप्त हो गई है। कृपया दोबारा कॉल करें या पेशेंट पोर्टल का उपयोग करें।",
        "consent_removed": "इस कॉल को जारी रखने की आपकी अनुमति उपलब्ध नहीं है। नमस्ते।",
        "fallback": (
            "माफ़ कीजिए, जानकारी समझने में समस्या हो रही है। "
            "कृपया पेशेंट पोर्टल का उपयोग करें या हमें फिर से कॉल करें। नमस्ते।"
        ),
    },
    "gu": {
        "language_failed": "માફ કરશો, તમારી ભાષાની પસંદગી સમજાઈ નહીં. કૃપા કરીને ફરીથી ફોન કરો. આવજો.",
        "no_input_retry": "તમારો અવાજ સંભળાયો નહીં. કૃપા કરીને ફોનની નજીક આવીને થોડું મોટેથી ફરીથી કહેશો?",
        "welcome": (
            "નમસ્તે, આ સ્માર્ટક્લિનિક તરફથી ફોન છે. "
            "તમારી એપોઇન્ટમેન્ટ બુક કરવામાં હું ખુશીથી મદદ કરીશ. "
            "તમારે કયા ડૉક્ટરને મળવું છે? નામ કહો, અથવા કેવા ડૉક્ટરની જરૂર છે તે કહો."
        ),
        "doctor_missing": (
            "માફ કરશો, હું સમજી શક્યો નહીં. ડૉક્ટરનું નામ કહો, અથવા કેવા ડૉક્ટરની જરૂર છે તે કહો."
        ),
        "doctors_found": "મને આ ડૉક્ટરો મળ્યા: {doctors}. ડૉક્ટરનું નામ કહો અથવા 1, 2 કે 3 દબાવો.",
        "doctor_selected": "બરાબર. હું ડૉ. {doctor} સાથેની એપોઇન્ટમેન્ટ તપાસું છું. તમે કઈ તારીખે આવવા માંગો છો?",
        "future_date": "માફ કરશો, તારીખ બરાબર સમજાઈ નહીં. તમે કઈ આવનારી તારીખે આવવા માંગો છો?",
        "no_slots": "આ તારીખે હાલમાં કોઈ સમય ઉપલબ્ધ નથી. શું તમે બીજી તારીખ પસંદ કરશો?",
        "slots_found": (
            "આ સમય ઉપલબ્ધ છે: {choices}. તમારા માટે કયો સમય અનુકૂળ છે? "
            "કૃપા કરીને વિકલ્પ 1, 2 અથવા 3 કહો અથવા દબાવો."
        ),
        "slot_choice": "માફ કરશો, સમયનો વિકલ્પ સમજાયો નહીં. કૃપા કરીને વિકલ્પ 1, 2 અથવા 3 કહો અથવા દબાવો.",
        "confirm": (
            "એકવાર ખાતરી કરું: ડૉ. {doctor} સાથે {date}ના રોજ {time} વાગ્યે. "
            "શું હું આ એપોઇન્ટમેન્ટ બુક કરું? હા અથવા ના કહો, અથવા હા માટે 1 અને ના માટે 2 દબાવો."
        ),
        "yes_no": "બુક કરવા માટે હા અથવા રદ કરવા માટે ના કહો, અથવા હા માટે 1 અને ના માટે 2 દબાવો.",
        "cancelled": "બરાબર, મેં એપોઇન્ટમેન્ટ બુક કરી નથી. તૈયાર હો ત્યારે ફરીથી ફોન કરજો. આવજો.",
        "booked": (
            "તમારી એપોઇન્ટમેન્ટ બુક થઈ ગઈ છે. ડૉ. {doctor} સાથે {date}ના રોજ {time} વાગ્યે મળવાનું છે. "
            "સ્માર્ટક્લિનિકમાં ફોન કરવા બદલ આભાર. આવજો."
        ),
        "slot_taken": "માફ કરશો, એ સમય હમણાં જ ભરાઈ ગયો. ચાલો, બીજી તારીખ તપાસીએ.",
        "parser_retry": (
            "માફ કરશો, તમારી વાત સમજી શક્યો નહીં. કૃપા કરીને ડૉક્ટરનું નામ અથવા ડૉક્ટરનો પ્રકાર ફરીથી કહેશો?"
        ),
        "no_input": "તમારો જવાબ સંભળાયો નહીં. કૃપા કરીને પેશન્ટ પોર્ટલનો ઉપયોગ કરો. આવજો.",
        "session_ended": "આ બુકિંગ કૉલ પૂરો થયો છે. કૃપા કરીને ફરીથી ફોન કરો અથવા પેશન્ટ પોર્ટલનો ઉપયોગ કરો.",
        "consent_removed": "આ કૉલ ચાલુ રાખવાની તમારી મંજૂરી હવે ઉપલબ્ધ નથી. આવજો.",
        "fallback": (
            "માફ કરશો, વિગતો સમજવામાં મુશ્કેલી થઈ રહી છે. "
            "કૃપા કરીને પેશન્ટ પોર્ટલનો ઉપયોગ કરો અથવા અમને ફરીથી ફોન કરો. આવજો."
        ),
    },
}

LANGUAGE_DIGITS = {"1": "en", "2": "hi", "3": "gu"}
LANGUAGE_SPEECH = {
    "en": ("english", "अंग्रेज़ी", "अंग्रेजी"),
    "hi": ("hindi", "हिंदी", "हिन्दी"),
    "gu": ("gujarati", "gujrati", "ગુજરાતી"),
}


def _voice_language(language: str) -> VoiceLanguage:
    return VOICE_LANGUAGES.get(language, VOICE_LANGUAGES["en"])


def _prompt(language: str, key: str, **values: str) -> str:
    prompts = VOICE_PROMPTS.get(language, VOICE_PROMPTS["en"])
    template = prompts.get(key, VOICE_PROMPTS["en"][key])
    return template.format(**values)


def _localized_date(value: str, language: str) -> str:
    selected_date = date.fromisoformat(value)
    months = {
        "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
        "hi": ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"),
        "gu": ("જાન્યુઆરી", "ફેબ્રુઆરી", "માર્ચ", "એપ્રિલ", "મે", "જૂન", "જુલાઈ", "ઑગસ્ટ", "સપ્ટેમ્બર", "ઑક્ટોબર", "નવેમ્બર", "ડિસેમ્બર"),
    }
    month_names = months.get(language, months["en"])
    return f"{selected_date.day} {month_names[selected_date.month - 1]} {selected_date.year}"


def _say(message: str, language: str = "en") -> str:
    response = ET.Element("Response")
    voice = _voice_language(language)
    ET.SubElement(response, "Say", {"language": voice["locale"], "voice": voice["voice"]}).text = message
    ET.SubElement(response, "Hangup")
    return ET.tostring(response, encoding="unicode")


def _gather(
    message: str,
    action_url: str,
    language: str = "en",
    hints: list[str] | None = None,
) -> str:
    response = ET.Element("Response")
    voice = _voice_language(language)
    gather_attributes = {
        "action": action_url,
        "input": "dtmf speech",
        "numDigits": "1",
        "language": voice["locale"],
        "method": "POST",
        "speechTimeout": "5",
        "timeout": "10",
        "actionOnEmptyResult": "true",
    }
    speech_model = VOICE_SPEECH_MODELS.get(language)
    if speech_model:
        gather_attributes["speechModel"] = speech_model
    recognized_hints = list(VOICE_SPEECH_HINTS.get(language, VOICE_SPEECH_HINTS["en"]))
    recognized_hints.extend(hints or [])
    recognized_hints = list(
        dict.fromkeys(
            hint.strip().replace(",", " ")
            for hint in recognized_hints
            if hint.strip() and len(hint.strip()) <= 100
        )
    )[:500]
    if recognized_hints:
        gather_attributes["hints"] = ",".join(recognized_hints)
    gather = ET.SubElement(
        response,
        "Gather",
        gather_attributes,
    )
    ET.SubElement(gather, "Say", {"language": voice["locale"], "voice": voice["voice"]}).text = message
    ET.SubElement(response, "Say", {"language": voice["locale"], "voice": voice["voice"]}).text = (
        _prompt(language, "no_input")
    )
    ET.SubElement(response, "Hangup")
    return ET.tostring(response, encoding="unicode")


def _language_menu(action_url: str, message: str | None = None) -> str:
    response = ET.Element("Response")
    voice = _voice_language("en")
    gather = ET.SubElement(
        response,
        "Gather",
        {
            "action": action_url,
            "input": "dtmf speech",
            "language": voice["locale"],
            "speechModel": "experimental_utterances",
            "hints": "English,Hindi,Gujarati,अंग्रेज़ी,हिंदी,ગુજરાતી",
            "numDigits": "1",
            "method": "POST",
            "speechTimeout": "3",
            "timeout": "7",
            "actionOnEmptyResult": "true",
        },
    )
    ET.SubElement(gather, "Say", {"language": voice["locale"], "voice": voice["voice"]}).text = (
        message or _prompt("en", "language_menu")
    )
    return ET.tostring(response, encoding="unicode")


def _selected_language(value: str) -> str | None:
    normalized = " ".join(value.casefold().split())
    selected = LANGUAGE_DIGITS.get(normalized)
    if selected is not None:
        return selected
    for language, names in LANGUAGE_SPEECH.items():
        for name in names:
            if name in normalized:
                return language
    return None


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


def _doctor_speech_hints(
    db: Session,
    doctors: list[dict[str, Any]] | None = None,
) -> list[str]:
    if doctors is None:
        doctors = [
            dict(row)
            for row in db.execute(
                text(
                    """
                    select profile.full_name, doctor.speciality
                    from public.doctors as doctor
                    join public.profiles as profile on profile.id = doctor.user_id
                    where profile.is_active = true
                    order by profile.full_name
                    limit 100
                    """
                )
            ).mappings().all()
        ]
    hints: list[str] = []
    for doctor in doctors:
        name = str(doctor.get("full_name") or doctor.get("name", "")).strip()
        speciality = str(doctor.get("speciality", "")).strip()
        if name:
            spoken_name = name
            for prefix in ("Dr. ", "Dr "):
                if name.casefold().startswith(prefix.casefold()):
                    spoken_name = name[len(prefix):].strip()
                    break
            hints.extend((name, f"Dr. {spoken_name}"))
        if speciality:
            hints.append(speciality)
    return hints


def _retry_or_end(
    db: Session,
    session_id: UUID,
    patient_id: UUID,
    state: dict[str, Any],
    action_url: str,
    message: str,
    language: str = "en",
    hints: list[str] | None = None,
) -> str:
    attempts = int(state.get("attempts", 0)) + 1
    if attempts >= MAX_INPUT_ATTEMPTS:
        _save_session(db, session_id, state, "fallback")
        _offer_portal_if_consented(db, patient_id)
        db.commit()
        return _say(_prompt(language, "fallback"), language)
    state["attempts"] = attempts
    _save_session(db, session_id, state)
    db.commit()
    return _gather(message, action_url, language, hints)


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
        return _say(_prompt("en", "session_ended"))
    patient_id = row["patient_id"]
    if patient_id is None:
        db.rollback()
        return _say(_prompt("en", "session_ended"))
    state = _state_dict(row["session_data"])
    language = state.get("language", "en")
    if not isinstance(language, str) or language not in VOICE_LANGUAGES:
        language = "en"
    logger.warning(
        "Voice booking input received: language=%s step=%s speech_present=%s",
        language,
        state.get("step", "doctor"),
        bool(speech.strip()),
    )
    if not row["consent_calls"]:
        _save_session(db, session_id, state, "fallback")
        db.commit()
        return _say(_prompt(language, "consent_removed"), language)
    if row["status"] in {"completed", "fallback", "failed"}:
        db.commit()
        return _say(_prompt(language, "session_ended"), language)
    if state.get("kind") == "follow_up_reminder":
        db.commit()
        return _say("This is a reminder from SmartClinic about your upcoming follow-up visit. Goodbye.")
    if state.get("kind") == "booking" and state.get("language") not in VOICE_LANGUAGES:
        if not state.get("language_prompted"):
            state["step"] = "language"
            state["language_prompted"] = True
            _save_session(db, session_id, state, "in_progress")
            db.commit()
            return _language_menu(action_url)
        selected_language = _selected_language(speech)
        if selected_language is None:
            attempts = int(state.get("attempts", 0)) + 1
            if attempts >= MAX_INPUT_ATTEMPTS:
                _save_session(db, session_id, state, "fallback")
                _offer_portal_if_consented(db, patient_id)
                db.commit()
                return _say(_prompt("en", "language_failed"))
            state["attempts"] = attempts
            _save_session(db, session_id, state)
            db.commit()
            return _language_menu(action_url, _prompt("en", "language_retry"))
        language = selected_language
        state["language"] = language
        state["step"] = "doctor"
        state["started"] = True
        state["attempts"] = 0
        _save_session(db, session_id, state, "in_progress")
        db.commit()
        return _gather(
            _prompt(language, "welcome"),
            action_url,
            language,
            _doctor_speech_hints(db),
        )
    if not speech.strip():
        step = state.get("step", "doctor")
        hints = None
        if step == "doctor":
            hints = _doctor_speech_hints(db)
        elif step == "doctor_choice":
            hints = _doctor_speech_hints(db, state.get("doctor_choices", []))
        return _retry_or_end(
            db,
            session_id,
            patient_id,
            state,
            action_url,
            _prompt(language, "no_input_retry"),
            language,
            hints,
        )
    step = state.get("step", "doctor")
    intent: VoiceUtteranceIntent | None = None
    if step == "doctor_choice" and speech in {"1", "2", "3"}:
        choices = state.get("doctor_choices", [])
        choice_index = int(speech) - 1
        if choice_index < len(choices):
            intent = VoiceUtteranceIntent(doctor_name=str(choices[choice_index]["name"]))
        else:
            intent = VoiceUtteranceIntent()
    elif step == "slot" and speech in {"1", "2", "3"}:
        intent = VoiceUtteranceIntent(slot_choice=int(speech))
    elif step == "confirm" and speech in {"1", "2"}:
        intent = VoiceUtteranceIntent(confirmation="yes" if speech == "1" else "no")

    if intent is None:
        try:
            intent = parse_voice_utterance(speech, language)
        except APIError as error:
            logger.warning("Voice booking parser failed with code %s.", error.detail.get("code", "VOICE_ERROR"))
            db.rollback()
            hints = None
            if step == "doctor":
                hints = _doctor_speech_hints(db)
            elif step == "doctor_choice":
                hints = _doctor_speech_hints(db, state.get("doctor_choices", []))
            return _retry_or_end(
                db,
                session_id,
                patient_id,
                state,
                action_url,
                _prompt(language, "parser_retry"),
                language,
                hints,
            )
    logger.warning(
        "Voice booking fields parsed: language=%s step=%s doctor=%s speciality=%s date=%s slot=%s confirmation=%s",
        language,
        step,
        intent.doctor_name is not None,
        intent.speciality is not None,
        intent.appointment_date is not None,
        intent.slot_choice is not None,
        intent.confirmation != "unclear",
    )
    if step == "doctor":
        candidates = _find_doctors(db, intent.doctor_name, intent.speciality)
        if not candidates:
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                _prompt(language, "doctor_missing"),
                language,
                _doctor_speech_hints(db),
            )
        if len(candidates) > 1:
            state["step"] = "doctor_choice"
            state["doctor_choices"] = [
                {"id": str(candidate["id"]), "name": candidate["full_name"], "speciality": candidate["speciality"]}
                for candidate in candidates[:3]
            ]
            state["attempts"] = 0
            number_words = {"en": ("one", "two", "three"), "hi": ("एक", "दो", "तीन"), "gu": ("એક", "બે", "ત્રણ")}
            option_word = {"en": "option", "hi": "विकल्प", "gu": "વિકલ્પ"}[language]
            doctors = "; ".join(
                f"{option_word} {number_words[language][index]}, Dr. {candidate['full_name']}"
                for index, candidate in enumerate(candidates[:3])
            )
            _save_session(db, session_id, state)
            db.commit()
            return _gather(
                _prompt(language, "doctors_found", doctors=doctors),
                action_url,
                language,
                _doctor_speech_hints(db, candidates[:3]),
            )
        state["doctor_id"] = str(candidates[0]["id"])
        state["doctor_name"] = str(candidates[0]["full_name"])
        state["step"] = "date"
        state["attempts"] = 0
        _save_session(db, session_id, state)
        db.commit()
        return _gather(
            _prompt(language, "doctor_selected", doctor=state["doctor_name"]),
            action_url,
            language,
        )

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
                _prompt(language, "doctor_missing"),
                language,
                _doctor_speech_hints(db, choices),
            )
        state["doctor_id"] = selected["id"]
        state["doctor_name"] = selected["name"]
        state.pop("doctor_choices", None)
        state["step"] = "date"
        state["attempts"] = 0
        _save_session(db, session_id, state)
        db.commit()
        return _gather(
            _prompt(language, "doctor_selected", doctor=state["doctor_name"]),
            action_url,
            language,
        )

    if step == "date":
        selected_date = intent.appointment_date
        if selected_date is None or selected_date < datetime.now(INDIA_TIME).date():
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                _prompt(language, "future_date"),
                language,
            )
        doctor_id = UUID(state["doctor_id"])
        slots = available_slots(db, doctor_id, selected_date)
        if not slots:
            state["attempts"] = 0
            _save_session(db, session_id, state)
            db.commit()
            return _gather(_prompt(language, "no_slots"), action_url, language)
        state["appointment_date"] = selected_date.isoformat()
        state["slots"] = [
            {"starts_at": slot["starts_at"].isoformat(), "label": slot["label"]}
            for slot in slots[:3]
        ]
        state["step"] = "slot"
        state["attempts"] = 0
        _save_session(db, session_id, state)
        db.commit()
        number_words = {"en": ("one", "two", "three"), "hi": ("एक", "दो", "तीन"), "gu": ("એક", "બે", "ત્રણ")}
        option_word = {"en": "option", "hi": "विकल्प", "gu": "વિકલ્પ"}[language]
        choices_text = "; ".join(
            f"{option_word} {number_words[language][index]}, {slot['label']}"
            for index, slot in enumerate(state["slots"])
        )
        return _gather(_prompt(language, "slots_found", choices=choices_text), action_url, language)

    if step == "slot":
        slots = state.get("slots", [])
        choice = intent.slot_choice
        if choice is None or choice > len(slots):
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                _prompt(language, "slot_choice"),
                language,
            )
        selected_slot = slots[choice - 1]
        state["selected_slot"] = selected_slot
        state["step"] = "confirm"
        state["attempts"] = 0
        _save_session(db, session_id, state)
        db.commit()
        return _gather(
            _prompt(
                language,
                "confirm",
                doctor=state["doctor_name"],
                date=_localized_date(state["appointment_date"], language),
                time=selected_slot["label"],
            ),
            action_url,
            language,
        )

    if step == "confirm":
        if intent.confirmation == "no":
            _save_session(db, session_id, state, "completed")
            db.commit()
            return _say(_prompt(language, "cancelled"), language)
        if intent.confirmation != "yes":
            return _retry_or_end(
                db, session_id, patient_id, state, action_url,
                _prompt(language, "yes_no"),
                language,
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
            schedule_appointment_notifications(db, appointment_id)
        except APIError as error:
            if error.detail.get("code") not in {"SLOT_FULL", "SLOT_TAKEN", "SLOT_UNAVAILABLE", "SLOT_NOT_FOUND"}:
                raise
            db.rollback()
            state["step"] = "date"
            state.pop("slots", None)
            state.pop("selected_slot", None)
            _save_session(db, session_id, state, "in_progress")
            db.commit()
            return _gather(_prompt(language, "slot_taken"), action_url, language)
        except IntegrityError as error:
            db.rollback()
            if appointment_conflict(error):
                state["step"] = "date"
                state.pop("slots", None)
                state.pop("selected_slot", None)
                _save_session(db, session_id, state, "in_progress")
                db.commit()
                return _gather(_prompt(language, "slot_taken"), action_url, language)
            raise
        state["appointment_id"] = str(appointment_id)
        _save_session(db, session_id, state, "completed")
        db.commit()
        return _say(
            _prompt(
                language,
                "booked",
                doctor=state["doctor_name"],
                date=_localized_date(state["appointment_date"], language),
                time=selected_slot["label"],
            ),
            language,
        )

    db.rollback()
    return _say(_prompt(language, "fallback"), language)


def _state_dict(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}
