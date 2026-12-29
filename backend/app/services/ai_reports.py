import re
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Literal
from uuid import UUID

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.errors import APIError
from app.schemas.ai import LabTestExplanation, ModelLabTest, ModelReportExplanation, ReportExplanation
from app.services.laboratory import validate_lab_report_pdf

MAX_REPORT_PAGES = 100
MAX_REPORT_TEXT_CHARS = 100_000
REPORT_EXPLANATION_DISCLAIMER = (
    "This explains your report. It is not a diagnosis. Please discuss it with your doctor."
)

_PII_LABEL = re.compile(
    r"(?im)^(\s*(?:patient\s*(?:name|id|no|number|code)|mobile|phone|email|"
    r"date\s+of\s+birth|dob|contact(?:\s+number)?)\s*[:#-]\s*).+$"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_INDIAN_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_CLINIC_ID = re.compile(r"(?i)\b(?:SC|VIS)-\d{4}-\d{5}\b")
_NUMERIC_VALUE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")


def sanitize_report_text(report_text: str) -> str:
    sanitized = _PII_LABEL.sub(r"\1[REDACTED]", report_text)
    sanitized = _EMAIL.sub("[REDACTED_EMAIL]", sanitized)
    sanitized = _INDIAN_PHONE.sub("[REDACTED_PHONE]", sanitized)
    sanitized = _CLINIC_ID.sub("[REDACTED_ID]", sanitized)
    sanitized = sanitized.strip()
    if not sanitized:
        raise APIError(422, "REPORT_TEXT_UNAVAILABLE", "No readable report text is available for explanation.")
    if len(sanitized) > MAX_REPORT_TEXT_CHARS:
        raise APIError(413, "REPORT_TEXT_TOO_LARGE", "The report contains too much text to explain safely.")
    return sanitized


def extract_sanitized_report_text(content: bytes) -> str:
    validate_lab_report_pdf(content, "application/pdf")
    try:
        reader = PdfReader(BytesIO(content), strict=False)
        if len(reader.pages) > MAX_REPORT_PAGES:
            raise APIError(413, "REPORT_TOO_MANY_PAGES", "Reports with more than 100 pages cannot be explained.")
        page_text = [page.extract_text() or "" for page in reader.pages]
    except APIError:
        raise
    except (PdfReadError, ValueError, OSError) as error:
        raise APIError(422, "REPORT_TEXT_UNAVAILABLE", "The PDF text could not be read for explanation.") from error
    return sanitize_report_text("\n".join(page_text))


def _numeric_value(value: str) -> Decimal | None:
    normalized = value.strip().replace(",", "")
    if not _NUMERIC_VALUE.fullmatch(normalized):
        return None
    try:
        number = Decimal(normalized)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def calculate_test_flag(test: ModelLabTest) -> Literal["Low", "Normal", "High", "Not flagged"]:
    value = _numeric_value(test.value)
    if value is None or test.ref_low is None or test.ref_high is None:
        return "Not flagged"
    lower = Decimal(str(test.ref_low))
    upper = Decimal(str(test.ref_high))
    if not lower.is_finite() or not upper.is_finite() or lower > upper:
        return "Not flagged"
    if value < lower:
        return "Low"
    if value > upper:
        return "High"
    return "Normal"


def build_report_explanation(
    report_id: UUID,
    model_result: ModelReportExplanation,
    *,
    cached: bool = False,
) -> ReportExplanation:
    return ReportExplanation(
        report_id=report_id,
        tests=[
            LabTestExplanation(**test.model_dump(), flag=calculate_test_flag(test))
            for test in model_result.tests
        ],
        explanation=model_result.explanation,
        summary=model_result.summary,
        disclaimer=REPORT_EXPLANATION_DISCLAIMER,
        cached=cached,
    )
