import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env", override=False)

TWILIO_WHATSAPP_SANDBOX_TEMPLATE_SID = "HXb5b62575e6e4ff6129ad7c8efe1f983e"


@dataclass(frozen=True)
class Settings:
    app_env: str
    frontend_url: str
    database_url: str | None
    supabase_url: str | None
    supabase_anon_key: str | None
    supabase_service_role_key: str | None = field(repr=False)
    sms_provider: str
    frontend_origins: tuple[str, ...] = ()
    pharmacy_near_expiry_days: int = 60
    verification_otp_channel: str = "patient_portal"
    payment_provider: str = "mock"
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = field(default=None, repr=False)
    razorpay_webhook_secret: str | None = field(default=None, repr=False)
    ai_provider: str = "mock"
    gemini_api_key: str | None = field(default=None, repr=False)
    gemini_model: str | None = None
    whatsapp_provider: str = "mock"
    voice_provider: str = "mock"
    voice_parser_provider: str = "mistral"
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = field(default=None, repr=False)
    twilio_sms_number: str | None = None
    twilio_voice_number: str | None = None
    twilio_whatsapp_number: str | None = None
    twilio_whatsapp_appointment_template_sid: str = TWILIO_WHATSAPP_SANDBOX_TEMPLATE_SID
    twilio_whatsapp_verification_template_sid: str | None = None
    public_api_url: str | None = None
    groq_api_key: str | None = field(default=None, repr=False)
    groq_model: str | None = None
    mistral_api_key: str | None = field(default=None, repr=False)
    mistral_model: str | None = None
    jobs_secret: str | None = field(default=None, repr=False)


def _pharmacy_near_expiry_days() -> int:
    value = os.getenv("PHARMACY_NEAR_EXPIRY_DAYS", "60").strip()
    try:
        days = int(value)
    except ValueError as error:
        raise ValueError("PHARMACY_NEAR_EXPIRY_DAYS must be a positive integer.") from error
    if days <= 0:
        raise ValueError("PHARMACY_NEAR_EXPIRY_DAYS must be a positive integer.")
    return days


def _frontend_origins(frontend_url: str, frontend_urls: str) -> tuple[str, ...]:
    origins = (origin.strip().rstrip("/") for origin in (frontend_url, *frontend_urls.split(",")))
    return tuple(dict.fromkeys(origin for origin in origins if origin))


def get_settings() -> Settings:
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")
    return Settings(
        app_env=os.getenv("APP_ENV", "development").strip().lower(),
        frontend_url=frontend_url,
        frontend_origins=_frontend_origins(frontend_url, os.getenv("FRONTEND_URLS", "")),
        database_url=os.getenv("DATABASE_URL", "").strip() or None,
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/") or None,
        supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", "").strip() or None,
        supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip() or None,
        sms_provider=os.getenv("SMS_PROVIDER", "mock").strip().lower(),
        verification_otp_channel=os.getenv("VERIFICATION_OTP_CHANNEL", "patient_portal").strip().lower(),
        pharmacy_near_expiry_days=_pharmacy_near_expiry_days(),
        payment_provider=os.getenv("PAYMENT_PROVIDER", "mock").strip().lower(),
        razorpay_key_id=os.getenv("RAZORPAY_KEY_ID", "").strip() or None,
        razorpay_key_secret=os.getenv("RAZORPAY_KEY_SECRET", "").strip() or None,
        razorpay_webhook_secret=os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip() or None,
        ai_provider=os.getenv("AI_PROVIDER", "mock").strip().lower(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip() or None,
        gemini_model=os.getenv("GEMINI_MODEL", "").strip() or None,
        whatsapp_provider=os.getenv("WHATSAPP_PROVIDER", "mock").strip().lower(),
        voice_provider=os.getenv("VOICE_PROVIDER", "mock").strip().lower(),
        voice_parser_provider=os.getenv("VOICE_PARSER_PROVIDER", "mistral").strip().lower(),
        twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip() or None,
        twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip() or None,
        twilio_sms_number=os.getenv("TWILIO_SMS_NUMBER", "").strip() or None,
        twilio_voice_number=os.getenv("TWILIO_VOICE_NUMBER", "").strip() or None,
        twilio_whatsapp_number=(
            os.getenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+14155238886").strip()
            or "whatsapp:+14155238886"
        ),
        twilio_whatsapp_appointment_template_sid=(
            os.getenv(
                "TWILIO_WHATSAPP_APPOINTMENT_TEMPLATE_SID",
                TWILIO_WHATSAPP_SANDBOX_TEMPLATE_SID,
            ).strip()
            or TWILIO_WHATSAPP_SANDBOX_TEMPLATE_SID
        ),
        twilio_whatsapp_verification_template_sid=(
            os.getenv("TWILIO_WHATSAPP_VERIFICATION_TEMPLATE_SID", "").strip() or None
        ),
        public_api_url=os.getenv("PUBLIC_API_URL", "").strip().rstrip("/") or None,
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip() or None,
        groq_model=os.getenv("GROQ_MODEL", "").strip() or None,
        mistral_api_key=os.getenv("MISTRAL_API_KEY", "").strip() or None,
        mistral_model=os.getenv("MISTRAL_MODEL", "").strip() or None,
        jobs_secret=os.getenv("JOBS_SECRET", "").strip() or None,
    )
