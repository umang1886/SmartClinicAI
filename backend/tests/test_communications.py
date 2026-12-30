import base64
import asyncio
import hashlib
import hmac
import json
import unittest
from collections.abc import Callable
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

from fastapi import BackgroundTasks
from sqlalchemy import text

from app.api.communications import (
    _dispatch_due_jobs_after_response,
    request_voice_booking_call,
    twilio_voice_webhook,
)
from app.api.communications import run_scheduled_jobs
from app.api.verification import request_lab_verification
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.schemas.communications import VoiceUtteranceIntent
from app.schemas.laboratory import VerificationRequest
from app.services import communications, jobs, notifications, voice_booking
from app.services.laboratory import derive_portal_verification_code, hash_verification_code


class Result:
    def __init__(
        self,
        *,
        row: dict[str, object] | None = None,
        rows: list[dict[str, object]] | None = None,
        scalar: object = None,
    ) -> None:
        self.row = row
        self.rows = rows or []
        self.scalar = scalar

    def mappings(self) -> "Result":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def all(self) -> list[dict[str, object]]:
        return self.rows

    def scalar_one_or_none(self) -> object:
        return self.scalar

    def scalar_one(self) -> object:
        return self.scalar


class RecordingSession:
    def __init__(self, *, first_row: dict[str, object] | None = None, first_scalar: object = None) -> None:
        self.first_row = first_row
        self.first_scalar = first_scalar
        self.statements: list[str] = []
        self.parameters: list[object] = []
        self.commits = 0
        self.rollbacks = 0
        self.inserted_appointment_id = uuid4()

    def execute(self, statement: object, parameters: object = None) -> Result:
        query = str(statement)
        self.statements.append(query)
        self.parameters.append(parameters)
        if len(self.statements) == 1 and "call.session_data" in query:
            return Result(row=self.first_row)
        if len(self.statements) == 1 and "select phone, consent_calls" in query:
            return Result(row=self.first_row)
        if len(self.statements) == 1 and "consent_whatsapp from public.patients" in query:
            return Result(scalar=self.first_scalar)
        if "insert into public.appointments" in query:
            return Result(scalar=self.inserted_appointment_id)
        if "returning id" in query:
            return Result(scalar=uuid4())
        return Result()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class AppointmentNotificationSession:
    def __init__(self, appointment: dict[str, object]) -> None:
        self.appointment = appointment
        self.statements: list[str] = []
        self.parameters: list[object] = []
        self.notification_ids = [uuid4(), uuid4()]

    def execute(self, statement: object, parameters: object = None) -> Result:
        query = str(statement)
        self.statements.append(query)
        self.parameters.append(parameters)
        if "select appointment.patient_id" in query:
            return Result(row=self.appointment)
        if "insert into public.notifications" in query:
            return Result(scalar=self.notification_ids.pop(0))
        return Result()


class AppointmentDispatchSession:
    def __init__(
        self,
        notification: dict[str, object],
        appointment: dict[str, object],
    ) -> None:
        self.notification = notification
        self.appointment = appointment
        self.statements: list[str] = []
        self.parameters: list[object] = []

    def execute(self, statement: object, parameters: object = None) -> Result:
        query = str(statement)
        self.statements.append(query)
        self.parameters.append(parameters)
        if "from public.notifications as notification" in query:
            return Result(row=self.notification)
        if "from public.appointments as appointment" in query:
            return Result(row=self.appointment)
        return Result()

    def commit(self) -> None:
        return None


class ConsentUpdateSession:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.commits = 0

    def execute(self, statement: object, _parameters: object = None) -> Result:
        _ = _parameters
        query = str(statement)
        self.statements.append(query)
        if "update public.patients" in query:
            return Result(row={"id": uuid4(), "consent_calls": True, "consent_whatsapp": False})
        return Result()

    def commit(self) -> None:
        self.commits += 1


class CommunicationTests(unittest.TestCase):
    def test_twilio_signature_uses_constant_time_hmac_verification(self) -> None:
        token = "test-auth-token"
        url = "https://clinic.example/api/v1/webhooks/twilio/voice?session_id=123"
        params = {"CallSid": "CA123", "SpeechResult": "book tomorrow"}
        digest = hmac.new(
            token.encode(),
            (url + "CallSidCA123SpeechResultbook tomorrow").encode(),
            hashlib.sha1,
        ).digest()
        signature = base64.b64encode(digest).decode()

        with patch.object(
            communications,
            "get_settings",
            return_value=SimpleNamespace(twilio_auth_token=token),
        ):
            self.assertTrue(communications.verify_twilio_signature(url, params, signature))
            self.assertFalse(communications.verify_twilio_signature(url, params, "invalid"))

    def test_twilio_voice_input_log_shows_presence_without_transcript(self) -> None:
        transcript = "private speech transcript"
        with (
            patch(
                "app.api.communications._twilio_form",
                new=AsyncMock(return_value={"SpeechResult": transcript, "Confidence": "0.91"}),
            ),
            patch(
                "app.api.communications.public_webhook_url",
                return_value="https://clinic.example/api/v1/webhooks/twilio/voice",
            ),
            patch("app.api.communications.handle_booking_voice_turn", return_value="<Response/>"),
            self.assertLogs("app.api.communications", level="WARNING") as logs,
        ):
            response = asyncio.run(
                twilio_voice_webhook(
                    SimpleNamespace(),
                    uuid4(),
                    RecordingSession(),
                    BackgroundTasks(),
                )  # type: ignore[arg-type]
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("type=speech present=True confidence=0.91", logs.output[0])
        self.assertNotIn(transcript, logs.output[0])

    def test_twilio_voice_webhook_schedules_job_dispatch_after_booking(self) -> None:
        background_tasks = BackgroundTasks()

        def booked_turn(
            db: object,
            call_id: UUID,
            speech: str,
            action_url: str,
            *,
            on_appointment_booked: Callable[[], None] | None = None,
        ) -> str:
            assert on_appointment_booked is not None
            on_appointment_booked()
            return "<Response/>"

        with (
            patch(
                "app.api.communications._twilio_form",
                new=AsyncMock(return_value={"Digits": "1"}),
            ),
            patch(
                "app.api.communications.public_webhook_url",
                return_value="https://clinic.example/api/v1/webhooks/twilio/voice",
            ),
            patch("app.api.communications.handle_booking_voice_turn", side_effect=booked_turn),
        ):
            response = asyncio.run(
                twilio_voice_webhook(
                    SimpleNamespace(),
                    uuid4(),
                    RecordingSession(),
                    background_tasks,
                )  # type: ignore[arg-type]
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(background_tasks.tasks), 1)
        self.assertIs(background_tasks.tasks[0].func, _dispatch_due_jobs_after_response)

    def test_mock_whatsapp_does_not_log_message_or_full_phone(self) -> None:
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(whatsapp_provider="mock", app_env="development"),
            ),
            self.assertLogs("app.services.communications", level="INFO") as logs,
        ):
            message_id = communications.send_whatsapp_message(
                "+919876543210",
                "Synthetic private message",
                template="test_template",
            )

        self.assertTrue(message_id.startswith("mock-"))
        self.assertNotIn("Synthetic private message", logs.output[0])
        self.assertNotIn("+919876543210", logs.output[0])

    def test_whatsapp_template_uses_sandbox_sender_and_content_variables(self) -> None:
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(
                    whatsapp_provider="twilio",
                    app_env="production",
                    twilio_account_sid="AC-test",
                    twilio_auth_token="test-token",
                    twilio_whatsapp_number="whatsapp:+14155238886",
                ),
            ),
            patch.object(communications, "_twilio_request", return_value="SM123") as request,
        ):
            result = communications.send_whatsapp_message(
                "+919876543210",
                "",
                template="appointment_confirmation",
                content_sid="HX-template",
                content_variables={"1": "29 December 2026", "2": "9:00 AM IST"},
            )

        payload = request.call_args.args[1]
        self.assertEqual(result, "SM123")
        self.assertEqual(payload["From"], "whatsapp:+14155238886")
        self.assertEqual(payload["To"], "whatsapp:+919876543210")
        self.assertEqual(payload["ContentSid"], "HX-template")
        self.assertEqual(
            json.loads(str(payload["ContentVariables"])),
            {"1": "29 December 2026", "2": "9:00 AM IST"},
        )
        self.assertNotIn("Body", payload)

    def test_mock_lab_otp_is_visible_at_default_uvicorn_log_level(self) -> None:
        db = RecordingSession()
        patient_id = uuid4()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="whatsapp",
                    whatsapp_provider="mock",
                    app_env="development",
                ),
            ),
            self.assertLogs("app.services.notifications", level="WARNING") as logs,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                patient_id,
                "+919876543210",
                "654321",
                "lab",
            )

        self.assertIn("Mock lab verification WhatsApp", logs.output[0])
        self.assertIn("code 654321", logs.output[0])
        self.assertNotIn("+919876543210", logs.output[0])

    def test_visit_verification_otp_uses_twilio_whatsapp_auth_template(self) -> None:
        db = RecordingSession()
        patient_id = uuid4()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="whatsapp",
                    whatsapp_provider="twilio",
                    app_env="production",
                    twilio_whatsapp_verification_template_sid="HX-verification",
                ),
            ),
            patch.object(
                notifications,
                "send_whatsapp_message",
                return_value="SM123",
            ) as send_whatsapp,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                patient_id,
                "+919876543210",
                "654321",
                "lab",
            )

        send_whatsapp.assert_called_once_with(
            "+919876543210",
            "",
            template="lab_visit_verification",
            content_sid="HX-verification",
            content_variables={"1": "654321"},
        )
        self.assertEqual(len(db.statements), 1)
        notification_parameters = db.parameters[0]
        self.assertIsInstance(notification_parameters, dict)
        self.assertEqual(notification_parameters["channel"], "whatsapp")
        payload = json.loads(str(notification_parameters["payload"]))
        self.assertEqual(payload["delivery_mode"], "twilio_whatsapp")
        self.assertEqual(payload["provider_message_id"], "SM123")
        self.assertNotIn("654321", str(payload))

    def test_twilio_visit_otp_requires_its_own_whatsapp_template(self) -> None:
        db = RecordingSession()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="whatsapp",
                    whatsapp_provider="twilio",
                    app_env="production",
                    twilio_whatsapp_verification_template_sid=None,
                ),
            ),
            patch.object(notifications, "send_whatsapp_message") as send_whatsapp,
            self.assertRaises(APIError) as error,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                uuid4(),
                "+919876543210",
                "654321",
                "pharmacy",
            )

        self.assertEqual(error.exception.detail["code"], "WHATSAPP_VERIFICATION_TEMPLATE_UNAVAILABLE")
        send_whatsapp.assert_not_called()
        self.assertEqual(db.statements, [])

    def test_visit_verification_otp_can_use_twilio_sms(self) -> None:
        db = RecordingSession()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="sms",
                    sms_provider="twilio",
                    app_env="production",
                ),
            ),
            patch.object(notifications, "send_sms_message", return_value="SM456") as send_sms,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                uuid4(),
                "+919876543210",
                "654321",
                "pharmacy",
            )

        send_sms.assert_called_once_with(
            "+919876543210",
            "Your SmartClinic verification code is 654321. It expires in 5 minutes. Do not share it.",
        )
        self.assertEqual(db.parameters[0]["channel"], "sms")
        payload = json.loads(str(db.parameters[0]["payload"]))
        self.assertEqual(payload["delivery_mode"], "twilio_sms")
        self.assertEqual(payload["provider_message_id"], "SM456")
        self.assertNotIn("654321", str(payload))

    def test_terminal_otp_is_logged_only_in_development_and_not_recorded_as_a_message(self) -> None:
        db = RecordingSession()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="terminal",
                    app_env="development",
                ),
            ),
            self.assertLogs("app.services.notifications", level="WARNING") as logs,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                uuid4(),
                "+919876543210",
                "654321",
                "lab",
            )

        self.assertIn("Terminal lab verification OTP", logs.output[0])
        self.assertIn("code 654321", logs.output[0])
        self.assertNotIn("+919876543210", logs.output[0])
        self.assertEqual(db.statements, [])

    def test_terminal_otp_is_rejected_in_production(self) -> None:
        db = RecordingSession()
        with (
            patch.object(
                notifications,
                "get_settings",
                return_value=SimpleNamespace(
                    verification_otp_channel="terminal",
                    app_env="production",
                ),
            ),
            self.assertRaises(APIError) as error,
        ):
            notifications.deliver_verification_otp(
                db,  # type: ignore[arg-type]
                uuid4(),
                "+919876543210",
                "654321",
                "pharmacy",
            )

        self.assertEqual(error.exception.detail["code"], "TERMINAL_OTP_DISABLED")
        self.assertEqual(db.statements, [])

    def test_visit_otp_requires_patient_whatsapp_consent(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        patient_id = uuid4()
        db = RecordingSession()
        with (
            patch(
                "app.api.verification.get_settings",
                return_value=SimpleNamespace(
                    supabase_service_role_key="test-key",
                    verification_otp_channel="whatsapp",
                ),
            ),
            patch(
                "app.api.verification._patient_and_phone",
                return_value={"id": patient_id, "phone": "+919876543210", "consent_whatsapp": False},
            ),
            patch("app.api.verification._active_visit") as active_visit,
            self.assertRaises(APIError) as error,
        ):
            request_lab_verification(
                VerificationRequest(patient_code="SC-2026-00124", purpose="lab"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertEqual(error.exception.detail["code"], "WHATSAPP_CONSENT_REQUIRED")
        active_visit.assert_not_called()

    def test_visit_otp_sms_channel_does_not_require_whatsapp_consent(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        patient_id = uuid4()
        db = RecordingSession()
        with (
            patch(
                "app.api.verification.get_settings",
                return_value=SimpleNamespace(
                    supabase_service_role_key="test-key",
                    verification_otp_channel="sms",
                ),
            ),
            patch(
                "app.api.verification._patient_and_phone",
                return_value={"id": patient_id, "phone": "+919876543210", "consent_whatsapp": False},
            ),
            patch("app.api.verification._active_visit", return_value={"id": uuid4(), "visit_code": "VIS-2026-00001"}),
            patch("app.api.verification.deliver_verification_otp") as deliver,
        ):
            result = request_lab_verification(
                VerificationRequest(patient_code="SC-2026-00124", purpose="lab"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertEqual(result.delivery_channel, "sms")
        deliver.assert_called_once()

    def test_terminal_otp_channel_returns_terminal_delivery_label(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        patient_id = uuid4()
        db = RecordingSession()
        with (
            patch(
                "app.api.verification.get_settings",
                return_value=SimpleNamespace(
                    supabase_service_role_key="test-key",
                    verification_otp_channel="terminal",
                    app_env="development",
                ),
            ),
            patch(
                "app.api.verification._patient_and_phone",
                return_value={"id": patient_id, "phone": "+919876543210", "consent_whatsapp": False},
            ),
            patch("app.api.verification._active_visit", return_value={"id": uuid4(), "visit_code": "VIS-2026-00001"}),
            patch("app.api.verification.deliver_verification_otp") as deliver,
        ):
            result = request_lab_verification(
                VerificationRequest(patient_code="SC-2026-00124", purpose="lab"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertEqual(result.delivery_channel, "terminal")
        deliver.assert_called_once()

    def test_patient_portal_channel_creates_authenticated_portal_code(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        patient_id = uuid4()
        db = RecordingSession()
        pepper = "service-role-test-key"
        with (
            patch(
                "app.api.verification.get_settings",
                return_value=SimpleNamespace(
                    supabase_service_role_key=pepper,
                    verification_otp_channel="patient_portal",
                    app_env="production",
                ),
            ),
            patch(
                "app.api.verification._patient_and_phone",
                return_value={"id": patient_id, "phone": "+919876543210", "consent_whatsapp": False},
            ),
            patch("app.api.verification._active_visit", return_value={"id": uuid4(), "visit_code": "VIS-2026-00001"}),
            patch("app.api.verification.deliver_verification_otp") as deliver,
        ):
            result = request_lab_verification(
                VerificationRequest(patient_code="SC-2026-00124", purpose="lab"),
                profile,
                db,  # type: ignore[arg-type]
            )

        challenge = db.parameters[1]
        self.assertEqual(result.delivery_channel, "patient_portal")
        code = derive_portal_verification_code(challenge["id"], pepper)
        self.assertEqual(challenge["code_hash"], hash_verification_code(challenge["id"], code, pepper))
        self.assertEqual(deliver.call_args.args[3], code)

    def test_twilio_sms_uses_configured_sms_sender(self) -> None:
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(
                    sms_provider="twilio",
                    app_env="production",
                    twilio_account_sid="AC-test",
                    twilio_auth_token="test-token",
                    twilio_sms_number="+15005550006",
                ),
            ),
            patch.object(communications, "_twilio_request", return_value="SM123") as request,
        ):
            result = communications.send_sms_message("+919876543210", "Your code is 123456.")

        self.assertEqual(result, "SM123")
        request.assert_called_once_with(
            "Messages.json",
            {
                "From": "+15005550006",
                "To": "+919876543210",
                "Body": "Your code is 123456.",
            },
        )

    def test_twilio_rejection_logs_http_status_and_provider_code_only(self) -> None:
        response = SimpleNamespace(
            is_error=True,
            status_code=400,
            json=lambda: {"code": 21212, "message": "Rejected destination +919876543210"},
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(twilio_account_sid="AC-test", twilio_auth_token="test-token"),
            ),
            patch.object(communications.httpx, "post", return_value=response),
            self.assertLogs("app.services.communications", level="WARNING") as logs,
            self.assertRaises(APIError) as error,
        ):
            communications._twilio_request("Calls.json", {"To": "+919876543210"})

        self.assertEqual(error.exception.detail["code"], "TWILIO_REQUEST_FAILED")
        self.assertIn("HTTP 400", logs.output[0])
        self.assertIn("21212", logs.output[0])
        self.assertNotIn("+919876543210", logs.output[0])

    def test_mock_communication_provider_is_rejected_outside_development(self) -> None:
        with patch.object(
            communications,
            "get_settings",
            return_value=SimpleNamespace(whatsapp_provider="mock", app_env="production"),
        ):
            with self.assertRaises(APIError) as error:
                communications.send_whatsapp_message("+919876543210", "Message", template="reminder")

        self.assertEqual(error.exception.detail["code"], "WHATSAPP_MOCK_DISABLED")

    def test_mistral_response_is_parsed_as_strict_json(self) -> None:
        response = SimpleNamespace(
            is_error=False,
            json=lambda: {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "doctor_name": "Dr. Shah",
                                    "speciality": None,
                                    "appointment_date": "2027-01-06",
                                    "slot_choice": 2,
                                    "confirmation": "yes",
                                }
                            )
                        }
                    }
                ]
            },
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(mistral_api_key="not-printed", mistral_model="test-model"),
            ),
            patch.object(communications.httpx, "post", return_value=response) as post,
        ):
            result = communications.parse_voice_utterance("Option two, yes")

        self.assertEqual(result, VoiceUtteranceIntent(
            doctor_name="Dr. Shah",
            appointment_date=date(2027, 1, 6),
            slot_choice=2,
            confirmation="yes",
        ))
        self.assertEqual(post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})
        timeout = post.call_args.kwargs["timeout"]
        self.assertEqual(timeout.connect, 3)
        self.assertEqual(timeout.read, 8)

    def test_groq_voice_parser_uses_selected_model_and_json_mode(self) -> None:
        response = SimpleNamespace(
            is_error=False,
            json=lambda: {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "doctor_name": "Dr. Shah",
                                    "speciality": None,
                                    "appointment_date": "2027-01-06",
                                    "slot_choice": 2,
                                    "confirmation": "yes",
                                }
                            )
                        }
                    }
                ]
            },
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(
                    voice_parser_provider="groq",
                    groq_api_key="groq-test-key",
                    groq_model="openai/gpt-oss-20b",
                ),
            ),
            patch.object(communications.httpx, "post", return_value=response) as post,
        ):
            result = communications.parse_voice_utterance("Option two, yes")

        self.assertEqual(result.doctor_name, "Dr. Shah")
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer groq-test-key")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "openai/gpt-oss-20b")
        response_format = post.call_args.kwargs["json"]["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
        self.assertEqual(
            response_format["json_schema"]["schema"]["required"],
            ["doctor_name", "speciality", "appointment_date", "slot_choice", "confirmation"],
        )

    def test_groq_invalid_date_reports_field_without_logging_output(self) -> None:
        response = SimpleNamespace(
            is_error=False,
            json=lambda: {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "doctor_name": None,
                                    "speciality": None,
                                    "appointment_date": "tomorrow",
                                    "slot_choice": None,
                                    "confirmation": "unclear",
                                }
                            )
                        }
                    }
                ]
            },
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(
                    voice_parser_provider="groq",
                    groq_api_key="not-printed",
                    groq_model="openai/gpt-oss-20b",
                ),
            ),
            patch.object(communications.httpx, "post", return_value=response),
            self.assertLogs("app.services.communications", level="WARNING") as logs,
            self.assertRaises(APIError) as error,
        ):
            communications.parse_voice_utterance("synthetic private speech")

        self.assertEqual(error.exception.detail["code"], "VOICE_RESPONSE_INVALID")
        self.assertIn("fields=appointment_date", logs.output[0])
        self.assertNotIn("tomorrow", logs.output[0])
        self.assertNotIn("synthetic private speech", logs.output[0])

    def test_mistral_http_failure_logs_status_without_response_body(self) -> None:
        response = SimpleNamespace(is_error=True, status_code=401)
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(mistral_api_key="not-printed", mistral_model="test-model"),
            ),
            patch.object(communications.httpx, "post", return_value=response),
            self.assertLogs("app.services.communications", level="WARNING") as logs,
            self.assertRaises(APIError) as error,
        ):
            communications.parse_voice_utterance("test phrase")

        self.assertEqual(error.exception.detail["code"], "VOICE_PARSER_UNAVAILABLE")
        self.assertIn("HTTP 401", logs.output[0])
        self.assertNotIn("not-printed", logs.output[0])
        self.assertNotIn("test phrase", logs.output[0])

    def test_parser_includes_selected_language_and_directory_normalization_rules(self) -> None:
        response = SimpleNamespace(
            is_error=False,
            json=lambda: {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "doctor_name": "Arjun",
                                    "speciality": "General Medicine",
                                    "appointment_date": None,
                                    "slot_choice": None,
                                    "confirmation": "unclear",
                                }
                            )
                        }
                    }
                ]
            },
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(mistral_api_key="not-printed", mistral_model="test-model"),
            ),
            patch.object(communications.httpx, "post", return_value=response) as post,
        ):
            result = communications.parse_voice_utterance("डॉ. अर्जुन के लिए अपॉइंटमेंट चाहिए", "hi")

        prompt = post.call_args.kwargs["json"]["messages"][1]["content"]
        self.assertIn("speaking Hindi", prompt)
        self.assertIn("Latin-letter transliteration", prompt)
        self.assertIn("natural mixing with English", prompt)
        self.assertIn("transliterated into Latin script", prompt)
        self.assertEqual(result.doctor_name, "Arjun")

    def test_parser_rejects_unexpected_model_fields(self) -> None:
        response = SimpleNamespace(
            is_error=False,
            json=lambda: {
                "choices": [{"message": {"content": '{"confirmation":"yes","book_now":true}'}}]
            },
        )
        with (
            patch.object(
                communications,
                "get_settings",
                return_value=SimpleNamespace(mistral_api_key="test-key", mistral_model="test-model"),
            ),
            patch.object(communications.httpx, "post", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            communications.parse_voice_utterance("yes")
        self.assertEqual(error.exception.detail["code"], "VOICE_RESPONSE_INVALID")

    def test_lab_report_notification_is_not_queued_without_whatsapp_consent(self) -> None:
        db = RecordingSession(first_scalar=False)

        queued = notifications.queue_lab_report_notification(db, uuid4(), uuid4(), "VIS-2026-00001")  # type: ignore[arg-type]

        self.assertFalse(queued)
        self.assertEqual(len(db.statements), 1)

    def test_follow_up_reminder_is_scheduled_at_nine_am_india_time_previous_day(self) -> None:
        db = RecordingSession()
        visit_id = uuid4()
        current = datetime(2026, 12, 28, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))

        notifications.schedule_follow_up_reminder(
            db,  # type: ignore[arg-type]
            visit_id,
            date(2027, 1, 5),
            now=current,
        )

        self.assertIn("status = 'cancelled'", db.statements[0])
        self.assertIn("follow_up_reminder", db.statements[1])
        params = db.parameters[1]
        assert isinstance(params, dict)
        self.assertEqual(params["run_at"], datetime(2027, 1, 4, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
        self.assertEqual(params["idempotency_key"], f"follow-up:{visit_id}:2027-01-05")

    def test_appointment_confirmation_and_two_hour_reminder_are_idempotently_queued(self) -> None:
        appointment_id = uuid4()
        patient_id = uuid4()
        starts_at = datetime(2027, 1, 5, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        current = datetime(2027, 1, 5, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        db = AppointmentNotificationSession(
            {
                "patient_id": patient_id,
                "starts_at": starts_at,
                "status": "confirmed",
                "consent_whatsapp": True,
            }
        )

        notifications.schedule_appointment_notifications(
            db,  # type: ignore[arg-type]
            appointment_id,
            now=current,
        )

        notification_inserts = [
            (query, params)
            for query, params in zip(db.statements, db.parameters)
            if "insert into public.notifications" in query
        ]
        job_inserts = [
            params
            for query, params in zip(db.statements, db.parameters)
            if "insert into public.jobs" in query and isinstance(params, dict)
        ]
        self.assertEqual(len(notification_inserts), 2)
        self.assertEqual(len(job_inserts), 2)
        self.assertTrue(
            all(
                "where idempotency_key is not null" in query
                for query, _ in notification_inserts
            )
        )
        confirmation_params = notification_inserts[0][1]
        reminder_params = notification_inserts[1][1]
        assert isinstance(confirmation_params, dict)
        assert isinstance(reminder_params, dict)
        self.assertEqual(confirmation_params["template"], "appointment_confirmation")
        self.assertEqual(reminder_params["template"], "appointment_reminder")
        self.assertEqual(
            confirmation_params["idempotency_key"],
            f"appointment-confirmation:{appointment_id}",
        )
        self.assertTrue(str(reminder_params["idempotency_key"]).startswith(f"appointment-reminder:{appointment_id}:"))
        self.assertEqual(
            job_inserts[0]["run_at"],
            current,
        )
        self.assertEqual(
            job_inserts[1]["run_at"],
            datetime(2027, 1, 5, 13, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
        )

    def test_appointment_notifications_are_not_queued_without_whatsapp_consent(self) -> None:
        db = AppointmentNotificationSession(
            {
                "patient_id": uuid4(),
                "starts_at": datetime(2027, 1, 5, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
                "status": "confirmed",
                "consent_whatsapp": False,
            }
        )

        notifications.schedule_appointment_notifications(
            db,  # type: ignore[arg-type]
            uuid4(),
            now=datetime(2027, 1, 5, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")),
        )

        self.assertFalse(any("insert into public.notifications" in query for query in db.statements))
        self.assertFalse(any("insert into public.jobs" in query for query in db.statements))

    def test_cancelling_appointment_notifications_marks_pending_jobs_cancelled(self) -> None:
        db = RecordingSession()
        appointment_id = uuid4()

        notifications.cancel_appointment_notifications(db, appointment_id)  # type: ignore[arg-type]

        self.assertIn("set status = 'cancelled'", db.statements[0])
        self.assertIn("'appointment_confirmation', 'appointment_reminder'", db.statements[0])
        self.assertIn("update public.jobs", db.statements[0])
        params = db.parameters[0]
        assert isinstance(params, dict)
        self.assertEqual(params["appointment_id"], str(appointment_id))

    def test_appointment_notification_dispatch_uses_localized_appointment_details(self) -> None:
        notification_id = uuid4()
        appointment_id = uuid4()
        patient_id = uuid4()
        starts_at = datetime(2027, 1, 5, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        db = AppointmentDispatchSession(
            {
                "id": notification_id,
                "patient_id": patient_id,
                "template": "appointment_confirmation",
                "payload": {"appointment_id": str(appointment_id)},
                "status": "queued",
                "phone": "+919876543210",
                "consent_whatsapp": True,
            },
            {
                "status": "confirmed",
                "starts_at": starts_at,
                "patient_name": "Test Patient",
                "consent_whatsapp": True,
                "doctor_name": "Arjun",
            },
        )
        with (
            patch.object(
                jobs,
                "get_settings",
                return_value=SimpleNamespace(
                    twilio_whatsapp_appointment_template_sid="HX-template",
                ),
            ),
            patch.object(jobs, "send_whatsapp_message", return_value="SM123") as send,
        ):
            jobs._dispatch_notification(db, {"notification_id": str(notification_id)})  # type: ignore[arg-type]

        self.assertEqual(send.call_args.args[:2], ("+919876543210", ""))
        self.assertEqual(
            send.call_args.kwargs["content_variables"],
            {
                "1": "5 January 2027",
                "2": "3:30 PM IST. Patient: Test Patient. Doctor: Dr. Arjun",
            },
        )
        self.assertEqual(send.call_args.kwargs["content_sid"], "HX-template")

    def test_stale_appointment_reminder_is_not_sent(self) -> None:
        notification_id = uuid4()
        appointment_id = uuid4()
        patient_id = uuid4()
        db = AppointmentDispatchSession(
            {
                "id": notification_id,
                "patient_id": patient_id,
                "template": "appointment_reminder",
                "payload": {
                    "appointment_id": str(appointment_id),
                    "starts_at": "2027-01-05T10:00:00+00:00",
                },
                "status": "queued",
                "phone": "+919876543210",
                "consent_whatsapp": True,
            },
            {
                "status": "confirmed",
                "starts_at": datetime(2027, 1, 5, 16, 0, tzinfo=ZoneInfo("Asia/Kolkata")),
                "patient_name": "Test Patient",
                "consent_whatsapp": True,
                "doctor_name": "Arjun",
            },
        )
        with patch.object(jobs, "send_whatsapp_message") as send:
            jobs._dispatch_notification(db, {"notification_id": str(notification_id)})  # type: ignore[arg-type]

        send.assert_not_called()
        self.assertTrue(any("set status = 'cancelled'" in query for query in db.statements))

    def test_patient_call_requires_explicit_call_consent(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=uuid4(),
        )
        db = RecordingSession(first_row={"phone": "+919876543210", "consent_calls": False})

        with self.assertRaises(APIError) as error:
            request_voice_booking_call(profile, db)  # type: ignore[arg-type]

        self.assertEqual(error.exception.detail["code"], "CALL_CONSENT_REQUIRED")
        self.assertEqual(len(db.statements), 1)

    def test_patient_call_binds_booking_state_as_json(self) -> None:
        patient_id = uuid4()
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=patient_id,
        )
        db = RecordingSession(first_row={"phone": "+919876543210", "consent_calls": True})

        with (
            patch(
                "app.api.communications.get_settings",
                return_value=SimpleNamespace(
                    voice_provider="twilio",
                    voice_parser_provider="groq",
                    groq_api_key="test-key",
                    groq_model="openai/gpt-oss-20b",
                ),
            ),
            patch(
                "app.api.communications.public_webhook_url",
                side_effect=lambda path: f"https://clinic.example/api/v1/{path}",
            ),
            patch("app.api.communications.start_outbound_call", return_value="CA123"),
        ):
            result = request_voice_booking_call(profile, db)  # type: ignore[arg-type]

        insert_index = next(
            index for index, query in enumerate(db.statements) if "insert into public.call_logs" in query
        )
        bound_parameters = text(db.statements[insert_index]).compile().params
        self.assertEqual(set(bound_parameters), {"patient_id", "session_data"})
        parameters = db.parameters[insert_index]
        assert isinstance(parameters, dict)
        self.assertEqual(
            json.loads(parameters["session_data"]),
            {"kind": "booking", "step": "language", "attempts": 0},
        )
        self.assertEqual(result.status, "requested")

    def test_follow_up_call_consent_updates_are_audited(self) -> None:
        from app.api.communications import update_communication_consents
        from app.schemas.communications import CommunicationConsentUpdate

        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Patient",
            email="patient@example.com",
            is_active=True,
        )
        db = ConsentUpdateSession()

        result = update_communication_consents(
            CommunicationConsentUpdate(consent_calls=True, consent_whatsapp=False),
            profile,
            db,  # type: ignore[arg-type]
        )

        self.assertTrue(result.consent_calls)
        self.assertFalse(result.consent_whatsapp)
        self.assertIn("patient.communication_consent.updated", db.statements[1])
        self.assertEqual(db.commits, 1)

    def test_voice_booking_starts_with_language_menu(self) -> None:
        session_id = uuid4()
        state = {"kind": "booking", "step": "language", "attempts": 0}
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "requested",
                "session_data": state,
                "consent_calls": True,
            }
        )

        twiml = voice_booking.handle_booking_voice_turn(
            db, session_id, "", "https://clinic.example/voice"
        )  # type: ignore[arg-type]

        gather = ET.fromstring(twiml).find("Gather")
        self.assertIsNotNone(gather)
        assert gather is not None
        self.assertEqual(gather.get("input"), "dtmf speech")
        self.assertEqual(gather.get("numDigits"), "1")
        self.assertEqual(gather.get("language"), "en-IN")
        self.assertIsNone(gather.get("speechModel"))
        self.assertEqual(gather.get("speechTimeout"), "auto")
        self.assertEqual(gather.get("timeout"), "15")
        self.assertIn("or say English", gather.findtext("Say", ""))
        self.assertIn("or say Hindi", gather.findtext("Say", ""))
        self.assertIn("or say Gujarati", gather.findtext("Say", ""))

    def test_voice_booking_accepts_spoken_language_choices(self) -> None:
        choices = (
            ("English please", "en"),
            ("I would like Hindi", "hi"),
            ("ગુજરાતી", "gu"),
        )
        for speech, language in choices:
            with self.subTest(language=language):
                session_id = uuid4()
                state = {
                    "kind": "booking",
                    "step": "language",
                    "attempts": 0,
                    "language_prompted": True,
                }
                db = RecordingSession(
                    first_row={
                        "patient_id": uuid4(),
                        "status": "in_progress",
                        "session_data": state,
                        "consent_calls": True,
                    }
                )

                twiml = voice_booking.handle_booking_voice_turn(
                    db, session_id, speech, "https://clinic.example/voice"
                )  # type: ignore[arg-type]

                gather = ET.fromstring(twiml).find("Gather")
                self.assertIsNotNone(gather)
                assert gather is not None
                self.assertEqual(
                    gather.get("language"),
                    voice_booking.VOICE_LANGUAGES[language]["locale"],
                )
                saved_state = json.loads(db.parameters[1]["session_data"])  # type: ignore[index]
                self.assertEqual(saved_state["language"], language)
                self.assertEqual(saved_state["step"], "doctor")

    def test_voice_booking_digit_selects_localized_speech_and_voice(self) -> None:
        choices = (
            ("1", "en", "en-IN", "Google.en-IN-Chirp3-HD-Aoede"),
            ("2", "hi", "hi-IN", "Google.hi-IN-Chirp3-HD-Aoede"),
            ("3", "gu", "gu-IN", "Google.gu-IN-Chirp3-HD-Aoede"),
        )
        for digit, language, locale, voice in choices:
            with self.subTest(language=language):
                session_id = uuid4()
                state = {
                    "kind": "booking",
                    "step": "language",
                    "attempts": 0,
                    "language_prompted": True,
                }
                db = RecordingSession(
                    first_row={
                        "patient_id": uuid4(),
                        "status": "in_progress",
                        "session_data": state,
                        "consent_calls": True,
                    }
                )

                twiml = voice_booking.handle_booking_voice_turn(
                    db, session_id, digit, "https://clinic.example/voice"
                )  # type: ignore[arg-type]

                gather = ET.fromstring(twiml).find("Gather")
                self.assertIsNotNone(gather)
                assert gather is not None
                self.assertEqual(gather.get("language"), locale)
                self.assertIsNone(gather.get("speechModel"))
                self.assertEqual(gather.get("input"), "dtmf speech")
                self.assertEqual(gather.get("numDigits"), "1")
                self.assertEqual(gather.get("speechTimeout"), "auto")
                self.assertEqual(gather.get("timeout"), "20")
                self.assertIn(voice_booking.VOICE_SPEECH_HINTS[language][0], gather.get("hints", ""))
                say = gather.find("Say")
                self.assertIsNotNone(say)
                assert say is not None
                self.assertEqual(say.get("voice"), voice)
                saved_state = json.loads(db.parameters[1]["session_data"])  # type: ignore[index]
                self.assertEqual(saved_state["language"], language)
                self.assertEqual(saved_state["step"], "doctor")

    def test_voice_recognition_hints_cover_doctor_names_and_specialities(self) -> None:
        hints = voice_booking._doctor_speech_hints(
            RecordingSession(),  # type: ignore[arg-type]
            [{"full_name": "Arjun Shah", "speciality": "Cardiology"}],
        )
        response = ET.fromstring(
            voice_booking._gather("किस डॉक्टर से मिलना है?", "https://clinic.example/voice", "hi", hints)
        )

        gather = response.find("Gather")
        self.assertIsNotNone(gather)
        assert gather is not None
        self.assertIn("Arjun Shah", gather.get("hints", ""))
        self.assertIn("Dr. Arjun Shah", gather.get("hints", ""))
        self.assertIn("Cardiology", gather.get("hints", ""))

    def test_empty_voice_input_gets_a_localized_retry_without_calling_parser(self) -> None:
        session_id = uuid4()
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": {"kind": "booking", "language": "hi", "step": "doctor", "attempts": 0},
                "consent_calls": True,
            }
        )
        with patch.object(voice_booking, "parse_voice_utterance") as parser:
            twiml = voice_booking.handle_booking_voice_turn(
                db, session_id, "", "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        parser.assert_not_called()
        gather = ET.fromstring(twiml).find("Gather")
        self.assertIsNotNone(gather)
        assert gather is not None
        self.assertIn("मुझे आपकी आवाज़ सुनाई नहीं दी", gather.findtext("Say", ""))

    def test_voice_booking_warning_logs_language_and_parse_fields_not_transcript(self) -> None:
        session_id = uuid4()
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": {"kind": "booking", "language": "en", "step": "doctor", "attempts": 0},
                "consent_calls": True,
            }
        )
        utterance = "synthetic private speech"
        with (
            patch.object(voice_booking, "parse_voice_utterance", return_value=VoiceUtteranceIntent()),
            patch.object(voice_booking, "_find_doctors", return_value=[]),
            self.assertLogs("app.services.voice_booking", level="WARNING") as logs,
        ):
            voice_booking.handle_booking_voice_turn(
                db, session_id, utterance, "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        self.assertIn("language=en step=doctor speech_present=True", logs.output[0])
        self.assertTrue(any("doctor=False" in line for line in logs.output))
        self.assertNotIn(utterance, "\n".join(logs.output))

    def test_third_unclear_voice_turn_ends_in_selected_language(self) -> None:
        session_id = uuid4()
        state = {"kind": "booking", "language": "hi", "step": "doctor", "attempts": 2}
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": state,
                "consent_calls": True,
            }
        )
        with (
            patch.object(voice_booking, "parse_voice_utterance", return_value=VoiceUtteranceIntent()),
            patch.object(voice_booking, "_find_doctors", return_value=[]),
        ):
            twiml = voice_booking.handle_booking_voice_turn(
                db, session_id, "unclear", "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        response = ET.fromstring(twiml)
        self.assertIn("माफ़ कीजिए, जानकारी समझने में समस्या", response.findtext("Say", ""))
        saved_session_index = next(
            index for index, query in enumerate(db.statements) if "set session_data" in query
        )
        saved_session = db.parameters[saved_session_index]
        assert isinstance(saved_session, dict)
        self.assertEqual(saved_session["status"], "fallback")

    def test_dtmf_slot_choice_skips_external_voice_parser(self) -> None:
        session_id = uuid4()
        slots = [
            {"starts_at": "2027-01-06T09:00:00+05:30", "label": "09:00 AM"},
            {"starts_at": "2027-01-06T09:30:00+05:30", "label": "09:30 AM"},
        ]
        state = {
            "kind": "booking",
            "language": "en",
            "step": "slot",
            "attempts": 0,
            "doctor_id": str(uuid4()),
            "doctor_name": "Dr. Test",
            "appointment_date": "2027-01-06",
            "slots": slots,
        }
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": state,
                "consent_calls": True,
            }
        )
        with patch.object(voice_booking, "parse_voice_utterance") as parser:
            twiml = voice_booking.handle_booking_voice_turn(
                db, session_id, "2", "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        parser.assert_not_called()
        saved_state = json.loads(db.parameters[1]["session_data"])  # type: ignore[index]
        self.assertEqual(saved_state["step"], "confirm")
        self.assertEqual(saved_state["selected_slot"], slots[1])
        self.assertIn("press 1 for yes", ET.fromstring(twiml).findtext("Gather/Say", ""))

    def test_dtmf_doctor_choice_skips_external_voice_parser(self) -> None:
        session_id = uuid4()
        doctor_id = uuid4()
        state = {
            "kind": "booking",
            "language": "en",
            "step": "doctor_choice",
            "attempts": 0,
            "doctor_choices": [
                {"id": str(uuid4()), "name": "Dr. A", "speciality": "Cardiology"},
                {"id": str(doctor_id), "name": "Dr. B", "speciality": "Dermatology"},
            ],
        }
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": state,
                "consent_calls": True,
            }
        )
        with patch.object(voice_booking, "parse_voice_utterance") as parser:
            voice_booking.handle_booking_voice_turn(
                db, session_id, "2", "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        parser.assert_not_called()
        saved_state = json.loads(db.parameters[1]["session_data"])  # type: ignore[index]
        self.assertEqual(saved_state["step"], "date")
        self.assertEqual(saved_state["doctor_id"], str(doctor_id))
        self.assertEqual(saved_state["doctor_name"], "Dr. B")

    def test_voice_booking_does_not_create_appointment_without_explicit_yes(self) -> None:
        session_id = uuid4()
        state = {
            "kind": "booking",
            "language": "en",
            "step": "confirm",
            "attempts": 0,
            "doctor_id": str(uuid4()),
            "doctor_name": "Dr. Test",
            "appointment_date": "2027-01-06",
            "selected_slot": {"starts_at": "2027-01-06T09:00:00+05:30", "label": "09:00 AM"},
        }
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": state,
                "consent_calls": True,
            }
        )
        with patch.object(
            voice_booking,
            "parse_voice_utterance",
            return_value=VoiceUtteranceIntent(confirmation="unclear"),
        ):
            twiml = voice_booking.handle_booking_voice_turn(
                db, session_id, "maybe", "https://clinic.example/voice"
            )  # type: ignore[arg-type]

        self.assertNotIn("insert into public.appointments", "\n".join(db.statements))
        self.assertIn("<Gather", twiml)
        self.assertEqual(db.commits, 1)

    def test_voice_booking_creates_appointment_after_explicit_yes(self) -> None:
        session_id = uuid4()
        callback_calls: list[None] = []
        state = {
            "kind": "booking",
            "language": "en",
            "step": "confirm",
            "attempts": 0,
            "doctor_id": str(uuid4()),
            "doctor_name": "Dr. Test",
            "appointment_date": "2027-01-06",
            "selected_slot": {"starts_at": "2027-01-06T09:00:00+05:30", "label": "09:00 AM"},
        }
        db = RecordingSession(
            first_row={
                "patient_id": uuid4(),
                "status": "in_progress",
                "session_data": state,
                "consent_calls": True,
                "consent_whatsapp": True,
            }
        )
        with (
            patch.object(
                voice_booking,
                "parse_voice_utterance",
                return_value=VoiceUtteranceIntent(confirmation="yes"),
            ) as parser,
            patch.object(
                voice_booking,
                "validate_slot",
                return_value=datetime(2027, 1, 6, 3, 30, tzinfo=ZoneInfo("UTC")),
            ),
            patch.object(voice_booking, "schedule_appointment_notifications") as schedule_notifications,
        ):
            twiml = voice_booking.handle_booking_voice_turn(
                db,
                session_id,
                "1",
                "https://clinic.example/voice",
                on_appointment_booked=lambda: callback_calls.append(None),
            )  # type: ignore[arg-type]

        parser.assert_not_called()
        self.assertEqual(callback_calls, [None])
        inserts = [query for query in db.statements if "insert into public.appointments" in query]
        self.assertEqual(len(inserts), 1)
        params = db.parameters[db.statements.index(inserts[0])]
        assert isinstance(params, dict)
        self.assertEqual(params["doctor_id"], UUID(state["doctor_id"]))
        self.assertIn("'ai_call'", inserts[0])
        self.assertIn("is booked", twiml)
        schedule_notifications.assert_called_once_with(db, db.inserted_appointment_id)

    def test_jobs_runner_rejects_missing_or_invalid_secret(self) -> None:
        with patch(
            "app.api.communications.get_settings",
            return_value=SimpleNamespace(jobs_secret="expected-secret"),
        ):
            with self.assertRaises(APIError) as error:
                run_scheduled_jobs(RecordingSession(), "wrong-secret")  # type: ignore[arg-type]
        self.assertEqual(error.exception.detail["code"], "JOBS_SECRET_INVALID")

    def test_jobs_runner_returns_claim_counts_after_authentication(self) -> None:
        with patch(
            "app.api.communications.get_settings",
            return_value=SimpleNamespace(jobs_secret="expected-secret"),
        ):
            result = run_scheduled_jobs(RecordingSession(), "expected-secret")  # type: ignore[arg-type]
        self.assertEqual(result, {"claimed": 0, "completed": 0, "failed": 0})

    def test_reminder_call_failure_schedules_only_one_thirty_minute_retry(self) -> None:
        session_id = uuid4()
        visit_id = uuid4()
        patient_id = uuid4()
        db = RecordingSession(
            first_row={
                "patient_id": patient_id,
                "session_data": {
                    "kind": "follow_up_reminder",
                    "visit_id": str(visit_id),
                    "follow_up_date": "2027-01-10",
                    "attempt": 1,
                },
                "consent_calls": True,
                "consent_whatsapp": True,
            }
        )
        current = datetime(2027, 1, 9, 8, 0, tzinfo=ZoneInfo("UTC"))

        jobs.schedule_reminder_retry(db, session_id, "no-answer", now=current)  # type: ignore[arg-type]

        insert_index = next(i for i, query in enumerate(db.statements) if "follow_up_retry" in query)
        params = db.parameters[insert_index]
        assert isinstance(params, dict)
        self.assertEqual(params["run_at"], datetime(2027, 1, 9, 8, 30, tzinfo=ZoneInfo("UTC")))
        self.assertEqual(json.loads(params["payload"])["attempt"], 2)


if __name__ == "__main__":
    unittest.main()
