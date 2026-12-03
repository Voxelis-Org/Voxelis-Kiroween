"""The website behind its custom domain.

A Cloudflare Worker on `[website].site_origin` (deploy/splattr/worker.js) passes every request on
to the function URL. Lambda then sees the function URL's own host and the Worker's address, so:

- `own_origin` gives the origin the visitor's browser is on: `site_origin` when the request says it
  came through the Worker, else the function URL. Only those two are ever given, so a made-up
  X-Forwarded-Host can only ever name our own domain.
- `through_proxy` puts the visitor's own address in `source_ip`, for the sign-in and enquiry limits,
  but only when the request carries the Worker's secret, whose SHA-256 is
  `[website].proxy_secret_sha256`. Without it the header is ignored.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.config import WebsiteConfig
    from app.web import Request

FORWARDED_HOST = "x-forwarded-host"
PROXY_SECRET = "x-splattr-proxy"
CLIENT_IP = "x-splattr-client-ip"


def own_origin(request: Request, wc: WebsiteConfig) -> str:
    if f"https://{request.headers.get(FORWARDED_HOST, '')}" == wc.site_origin:
        return wc.site_origin
    return f"https://{request.host}"


def allowed_origins(request: Request, wc: WebsiteConfig) -> tuple[str, str]:
    """The origins a form post may come from: the function URL's and the custom domain's."""
    return f"https://{request.host}", wc.site_origin


def vouched(request: Request, wc: WebsiteConfig) -> bool:
    secret = request.headers.get(PROXY_SECRET)
    if not wc.proxy_secret_sha256 or secret is None:
        return False
    digest = hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()
    return hmac.compare_digest(digest, wc.proxy_secret_sha256)


def through_proxy(request: Request, wc: WebsiteConfig) -> Request:
    """The request with the visitor's own address, when the Worker vouches for it."""
    if not vouched(request, wc):
        return request
    try:
        address = ipaddress.ip_address(request.headers.get(CLIENT_IP, "").strip())
    except ValueError:
        return request
    return replace(request, source_ip=str(address))
