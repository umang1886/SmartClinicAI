import hashlib
import hmac
from uuid import UUID

from app.core.errors import APIError

MAX_LAB_REPORT_BYTES = 10 * 1024 * 1024


def hash_verification_code(challenge_id: UUID, code: str, pepper: str) -> str:
    message = f"{challenge_id}:{code}".encode()
    return hmac.new(pepper.encode(), message, hashlib.sha256).hexdigest()


def derive_portal_verification_code(challenge_id: UUID, pepper: str) -> str:
    message = f"patient-portal-verification:{challenge_id}".encode()
    digest = hmac.new(pepper.encode(), message, hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


def verification_code_matches(challenge_id: UUID, code: str, pepper: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_verification_code(challenge_id, code, pepper), expected_hash)


def mask_phone(phone: str) -> str:
    if len(phone) <= 4:
        return "****"
    prefix = phone[:3] if phone.startswith("+") and len(phone) > 7 else ""
    masked_length = len(phone) - len(prefix) - 4
    return f"{prefix}{'*' * masked_length}{phone[-4:]}"


def validate_lab_report_pdf(content: bytes, content_type: str | None) -> None:
    if len(content) > MAX_LAB_REPORT_BYTES:
        raise APIError(413, "REPORT_TOO_LARGE", "PDF reports must be 10 MB or smaller.")
    if not content:
        raise APIError(422, "REPORT_EMPTY", "Choose a PDF report to upload.")
    if content_type is None or content_type.split(";", 1)[0].strip().lower() != "application/pdf":
        raise APIError(415, "REPORT_TYPE_INVALID", "Only PDF reports can be uploaded.")
    if b"%PDF-" not in content[:1024]:
        raise APIError(422, "REPORT_PDF_INVALID", "The uploaded file is not a valid PDF.")
