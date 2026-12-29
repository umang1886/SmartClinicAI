import hashlib
import hmac
from dataclasses import dataclass

import httpx

from app.core.config import get_settings
from app.core.errors import APIError


@dataclass(frozen=True)
class RazorpayOrder:
    id: str
    amount: int
    currency: str


@dataclass(frozen=True)
class RazorpayPayment:
    id: str
    order_id: str
    amount: int
    currency: str
    status: str


def payment_provider() -> str:
    provider = get_settings().payment_provider
    if provider not in {"mock", "razorpay"}:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "The configured payment provider is not supported.")
    if provider == "mock" and get_settings().app_env not in {"development", "test"}:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Mock payments are disabled outside development and test.")
    return provider


def create_razorpay_order(amount_paise: int, receipt: str) -> RazorpayOrder:
    settings = get_settings()
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay is not configured.")
    try:
        response = httpx.post(
            "https://api.razorpay.com/v1/orders",
            auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
            json={"amount": amount_paise, "currency": "INR", "receipt": receipt},
            timeout=15,
        )
    except httpx.RequestError as error:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay could not be reached.") from error
    if response.is_error:
        raise APIError(503, "PAYMENT_ORDER_FAILED", "Razorpay could not create the payment order.")
    try:
        payload = response.json()
        order = RazorpayOrder(
            id=payload["id"],
            amount=payload["amount"],
            currency=payload["currency"],
        )
    except (ValueError, KeyError, TypeError) as error:
        raise APIError(503, "PAYMENT_PROVIDER_INVALID_RESPONSE", "Razorpay returned an invalid order.") from error
    if (
        not isinstance(order.id, str)
        or order.amount != amount_paise
        or order.currency != "INR"
    ):
        raise APIError(503, "PAYMENT_PROVIDER_INVALID_RESPONSE", "Razorpay returned an order with unexpected details.")
    return order


def fetch_razorpay_payment(payment_id: str) -> RazorpayPayment:
    settings = get_settings()
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay is not configured.")
    try:
        response = httpx.get(
            f"https://api.razorpay.com/v1/payments/{payment_id}",
            auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
            timeout=15,
        )
    except httpx.RequestError as error:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay could not be reached.") from error
    if response.is_error:
        raise APIError(409, "PAYMENT_NOT_VERIFIED", "Razorpay could not verify this payment.")
    try:
        payload = response.json()
        payment = RazorpayPayment(
            id=payload["id"],
            order_id=payload["order_id"],
            amount=payload["amount"],
            currency=payload["currency"],
            status=payload["status"],
        )
    except (ValueError, KeyError, TypeError) as error:
        raise APIError(503, "PAYMENT_PROVIDER_INVALID_RESPONSE", "Razorpay returned an invalid payment.") from error
    return payment


def verify_checkout_signature(order_id: str, payment_id: str, signature: str) -> bool:
    secret = get_settings().razorpay_key_secret
    if not secret:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay is not configured.")
    expected = hmac.new(
        secret.encode(),
        f"{order_id}|{payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    secret = get_settings().razorpay_webhook_secret
    if not secret:
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay webhooks are not configured.")
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
