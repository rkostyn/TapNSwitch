"""Changes in the admin panel must come from the admin panel's own origin, so
another website can't act as a signed-in Admin even if SameSite fails."""
import re

from fastapi import Request
from fastapi.responses import JSONResponse

from app.logger import get_logger
from app.origins import origin_of
from app.settings import get_settings

logger = get_logger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Anything that would end the host, or start it over, once it is in a URL
_NOT_A_HOST = re.compile(r"[/?#@\\\s]")


def _own_origin(request: Request) -> str | None:
    """The origin a browser has open when it calls this API; None when the Host
    header is missing or malformed. TLS ends at a proxy in production, so the
    request itself always looks like plain HTTP there."""
    host = request.headers.get("Host", "")
    if _NOT_A_HOST.search(host):
        return None
    scheme = "https" if get_settings().is_production else request.scope["scheme"]
    return origin_of(f"{scheme}://{host}")


async def admin_origin_middleware(request: Request, call_next):
    """Refuse anything under /admin that isn't a read, sign-in included, unless
    its Origin (or its Referer, when there is no Origin) is our own."""
    # Not request.url: it is built from the Host header, which the caller chooses
    path = request.scope["path"]
    if request.method in _SAFE_METHODS or not (path == "/admin" or path.startswith("/admin/")):
        return await call_next(request)

    source = request.headers.get("Origin")
    if source is None:
        source = request.headers.get("Referer", "")
    given, own = origin_of(source), _own_origin(request)
    if own is None or given != own:
        logger.warning("Refused an admin %s from origin %r; the panel's own is %r", request.method, given, own)
        return JSONResponse(
            status_code=403,
            content={"detail": "This request didn't come from the admin panel's own address. "
                               "Reload the page and try again."},
        )
    return await call_next(request)
