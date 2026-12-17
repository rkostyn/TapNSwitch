from typing import Any

import httpx

from app.integrations.checkfront.parser import iter_checkfront_index_entries
from app.logger import get_logger
from app.settings import get_settings

logger = get_logger(__name__)


class CheckfrontApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class CheckfrontApiClient:
    PAGE_LIMIT = 100
    MAX_FALLBACK_PAGES = 100

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        api_secret: str,
        client_ip: str = "127.0.0.1",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._auth = (api_key, api_secret)
        self._client_ip = client_ip
        self._transport = transport

    @classmethod
    def from_env(cls) -> "CheckfrontApiClient | None":
        settings = get_settings()
        base_url = settings.checkfront_api_url.rstrip("/")
        if not base_url or not settings.checkfront_api_key or not settings.checkfront_api_secret:
            return None
        return cls(
            base_url=base_url,
            api_key=settings.checkfront_api_key,
            api_secret=settings.checkfront_api_secret,
            client_ip=settings.checkfront_api_client_ip,
        )

    @classmethod
    def from_account(cls, account) -> "CheckfrontApiClient | None":
        """A client for a ``CheckfrontAccount``, or None without API credentials."""
        if not account or not account.api_configured:
            return None
        return cls(
            base_url=account.api_url,
            api_key=account.api_key,
            api_secret=account.api_secret,
            client_ip=get_settings().checkfront_api_client_ip,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "X-Forwarded-For": self._client_ip,
        }

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        async with httpx.AsyncClient(timeout=30.0, transport=self._transport) as client:
            response = await client.get(
                url,
                params=params,
                auth=self._auth,
                headers=self._headers(),
            )
        if response.status_code >= 400:
            logger.warning("Checkfront API %s failed: %s", path, response.status_code)
            raise CheckfrontApiError(
                f"Checkfront API request failed ({response.status_code})",
                status_code=response.status_code,
            )
        payload = response.json()
        if not isinstance(payload, dict):
            raise CheckfrontApiError("Checkfront API returned an unexpected response")
        request_meta = payload.get("request")
        if isinstance(request_meta, dict) and request_meta.get("status") not in (None, "OK"):
            raise CheckfrontApiError(f"Checkfront API error: {request_meta.get('status')}")
        return payload

    async def list_bookings(
        self,
        *,
        start_date: str = "today",
        status_id: str | None = None,
    ) -> list[dict[str, Any]]:
        page = 1
        entries: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        warned_missing_meta = False
        while True:
            params: dict[str, Any] = {"start_date": start_date, "page": page, "limit": self.PAGE_LIMIT}
            if status_id:
                params["status_id"] = status_id
            payload = await self._get("booking/index", params=params)
            page_entries = list(iter_checkfront_index_entries(payload))
            request_meta = payload.get("request")
            if not isinstance(request_meta, dict) or request_meta.get("pages") is None:
                if not warned_missing_meta:
                    logger.warning(
                        "Checkfront booking/index page %d omitted pagination metadata (%d entries)",
                        page,
                        len(page_entries),
                    )
                    warned_missing_meta = True
                fresh_entries: list[dict[str, Any]] = []
                new_keys: set[str] = set()
                for entry in page_entries:
                    key = str(entry.get("booking_id") or entry.get("id") or entry.get("code") or "")
                    if key:
                        if key in seen_keys or key in new_keys:
                            continue
                        new_keys.add(key)
                    fresh_entries.append(entry)
                entries.extend(fresh_entries)
                seen_keys.update(new_keys)
                if len(page_entries) < self.PAGE_LIMIT or not new_keys or page >= self.MAX_FALLBACK_PAGES:
                    break
                page += 1
                continue
            entries.extend(page_entries)
            pages = int(request_meta.get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return entries

    async def get_booking(self, booking_id: str, *, code: str | None = None) -> dict[str, Any]:
        try:
            return await self._get(f"booking/{booking_id}")
        except CheckfrontApiError:
            if code and code != booking_id:
                logger.info("Retrying Checkfront booking %s by code %s", booking_id, code)
                return await self._get(f"booking/{code}")
            raise
