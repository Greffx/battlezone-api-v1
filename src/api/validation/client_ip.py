"""
@module: client ip
"""

from typing import Optional

from fastapi import Request


def client_ip(request: Request) -> Optional[str]:
    """IP of the person behind the request, as a hint for the captcha provider

    Behind the reverse proxy the socket address is the proxy's, so the first
    address of X-Forwarded-For comes first. It is only a hint to Cloudflare,
    never used to decide anything here.

    Args:
        request (Request): http request
    Returns:
        Optional[str]: the IP, or None when it is unknown
    """
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()

    return forwarded or (request.client.host if request.client else None)
