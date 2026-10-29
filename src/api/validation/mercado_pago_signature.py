"""
@module: mercado_pago_signature
"""

import hashlib
import hmac
import logging
from typing import Optional

from fastapi import Request

from utils.config import ApiConfig
from utils.exceptions.common_exceptions import UnauthorizedException

logger = logging.getLogger(__name__)


def is_valid_signature(
    *,
    secret: Optional[str],
    signature: Optional[str],
    request_id: Optional[str],
    data_id: Optional[str],
) -> bool:
    """Check the x-signature header of a Mercado Pago notification

    The gateway signs "id:<data.id>;request-id:<x-request-id>;ts:<ts>;" with
    HMAC-SHA256 and the secret of the webhook, and sends "ts=<ts>,v1=<hash>".

    Args:
        secret (Optional[str]): webhook secret
        signature (Optional[str]): x-signature header
        request_id (Optional[str]): x-request-id header
        data_id (Optional[str]): data.id query parameter
    Returns:
        bool: True only when every part is present and the hash matches
    """
    if not (secret and signature and request_id and data_id):
        return False

    parts = dict(
        part.strip().split("=", 1) for part in signature.split(",") if "=" in part
    )
    timestamp = parts.get("ts")
    received_hash = parts.get("v1")

    if not (timestamp and received_hash):
        return False

    # The gateway lowercases an alphanumeric data.id before signing it.
    manifest = f"id:{data_id.lower()};request-id:{request_id};ts:{timestamp};"
    expected_hash = hmac.new(
        secret.encode(), manifest.encode(), hashlib.sha256
    ).hexdigest()

    # Bytes, because compare_digest raises on a str with non-ASCII characters.
    return hmac.compare_digest(expected_hash.encode(), received_hash.encode())


def verify_mercado_pago_signature(request: Request) -> None:
    """Refuse a webhook call that was not signed by Mercado Pago

    Args:
        request (Request): incoming request
    Raises:
        UnauthorizedException: 401 when the signature is missing or wrong
    """
    valid = is_valid_signature(
        secret=ApiConfig.mercado_pago_webhook_secret(),
        signature=request.headers.get("x-signature"),
        request_id=request.headers.get("x-request-id"),
        data_id=request.query_params.get("data.id"),
    )

    if not valid:
        logger.warning("Mercado Pago webhook refused: invalid signature.")
        raise UnauthorizedException("Invalid webhook signature.")
