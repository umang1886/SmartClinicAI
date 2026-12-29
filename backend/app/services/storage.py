from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.errors import APIError
from app.services.laboratory import validate_lab_report_pdf

LAB_REPORT_BUCKET = "clinic-lab-reports"
RECEIPT_BUCKET = "clinic-receipts"
SIGNED_URL_TTL_SECONDS = 600


def _storage_url(
    object_path: str | None = None,
    *,
    action: str = "object",
    bucket: str = LAB_REPORT_BUCKET,
) -> str:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise APIError(503, "STORAGE_UNAVAILABLE", "Private file storage is not configured.")
    base = f"{settings.supabase_url}/storage/v1/{action}/{bucket}"
    if object_path is not None:
        base = f"{base}/{quote(object_path, safe='/')}"
    return base


def _storage_headers(content_type: str | None = None) -> dict[str, str]:
    settings = get_settings()
    if not settings.supabase_service_role_key:
        raise APIError(503, "STORAGE_UNAVAILABLE", "Private file storage is not configured.")
    headers = {
        "apikey": settings.supabase_service_role_key,
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _raise_storage_error(error: httpx.RequestError) -> None:
    raise APIError(503, "STORAGE_UNAVAILABLE", "The private report storage service could not be reached.") from error


def upload_pdf(object_path: str, content: bytes) -> None:
    _upload_pdf(object_path, content, bucket=LAB_REPORT_BUCKET, upsert=False, label="report")


def download_report_pdf(object_path: str) -> bytes:
    try:
        with httpx.Client(timeout=20) as client:
            response = client.get(
                _storage_url(object_path, bucket=LAB_REPORT_BUCKET),
                headers=_storage_headers(),
            )
    except httpx.RequestError as error:
        _raise_storage_error(error)
    if response.is_error:
        raise APIError(503, "REPORT_DOWNLOAD_FAILED", "The private report could not be read for explanation.")
    validate_lab_report_pdf(response.content, response.headers.get("content-type"))
    return response.content


def upload_receipt_pdf(object_path: str, content: bytes) -> None:
    _upload_pdf(object_path, content, bucket=RECEIPT_BUCKET, upsert=True, label="receipt")


def _upload_pdf(
    object_path: str,
    content: bytes,
    *,
    bucket: str,
    upsert: bool,
    label: str,
) -> None:
    try:
        with httpx.Client(timeout=20) as client:
            response = client.post(
                _storage_url(object_path, bucket=bucket),
                content=content,
                headers={**_storage_headers("application/pdf"), "x-upsert": str(upsert).lower()},
            )
    except httpx.RequestError as error:
        _raise_storage_error(error)
    if response.is_error:
        raise APIError(503, f"{label.upper()}_UPLOAD_FAILED", f"The PDF could not be saved to private {label} storage.")


def delete_object(object_path: str) -> None:
    try:
        with httpx.Client(timeout=10) as client:
            response = client.request(
                "DELETE",
                _storage_url(),
                json={"prefixes": [object_path]},
                headers=_storage_headers("application/json"),
            )
    except httpx.RequestError as error:
        _raise_storage_error(error)
    if response.is_error:
        raise APIError(503, "REPORT_CLEANUP_FAILED", "The uploaded file could not be removed after a database error.")


def create_signed_url(object_path: str) -> str:
    return _create_signed_url(object_path, bucket=LAB_REPORT_BUCKET, label="report")


def create_signed_receipt_url(object_path: str) -> str:
    return _create_signed_url(object_path, bucket=RECEIPT_BUCKET, label="receipt")


def _create_signed_url(object_path: str, *, bucket: str, label: str) -> str:
    try:
        with httpx.Client(timeout=10) as client:
            response = client.post(
                _storage_url(object_path, action="object/sign", bucket=bucket),
                json={"expiresIn": SIGNED_URL_TTL_SECONDS},
                headers=_storage_headers("application/json"),
            )
    except httpx.RequestError as error:
        _raise_storage_error(error)
    if response.is_error:
        raise APIError(503, f"{label.upper()}_LINK_FAILED", f"A secure {label} link could not be created.")
    try:
        result = response.json()
    except ValueError as error:
        raise APIError(503, f"{label.upper()}_LINK_FAILED", "Storage returned an invalid private file link.") from error
    signed_path = result.get("signedURL") if isinstance(result, dict) else None
    if not isinstance(signed_path, str) or not signed_path:
        raise APIError(503, f"{label.upper()}_LINK_FAILED", "Storage returned an invalid private file link.")
    if signed_path.startswith("http://") or signed_path.startswith("https://"):
        return signed_path
    settings = get_settings()
    if not settings.supabase_url:
        raise APIError(503, "STORAGE_UNAVAILABLE", "Private report storage is not configured.")
    return f"{settings.supabase_url}/storage/v1{signed_path if signed_path.startswith('/') else f'/{signed_path}'}"
