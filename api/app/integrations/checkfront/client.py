import json
from typing import Any

from app.integrations.checkfront.parser import iter_checkfront_index_entries
from app.integrations.public_http import get_public
from app.logger import get_logger
from app.settings import get_settings

logger = get_logger(__name__)


class CheckfrontApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _entry_key(entry: dict[str, Any]) -> str:
    return str(
        entry.get("booking_id")
        or entry.get("id")
        or entry.get("code")
        or json.dumps(entry, sort_keys=True, default=str)
    )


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
    ):
        self._base_url = base_url.rstrip("/")
        self._auth = (api_key, api_secret)
        self._client_ip = client_ip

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
        response = await get_public(
            url, system="Checkfront", error=CheckfrontApiError, params=params, auth=self._auth, headers=self._headers(),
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
        known_pages: int | None = None
        warned_missing_meta = False
        while True:
            params: dict[str, Any] = {"start_date": start_date, "page": page, "limit": self.PAGE_LIMIT}
            if status_id:
                params["status_id"] = status_id
            payload = await self._get("booking/index", params=params)
            page_entries = list(iter_checkfront_index_entries(payload))
            request_meta = payload.get("request")
            raw_pages = request_meta.get("pages") if isinstance(request_meta, dict) else None
            if raw_pages is not None:
                known_pages = int(raw_pages or 1)
            elif not warned_missing_meta:
                logger.warning(
                    "Checkfront booking/index page %d omitted pagination metadata (%d entries)",
                    page,
                    len(page_entries),
                )
                warned_missing_meta = True

            added_any = False
            for entry in page_entries:
                key = _entry_key(entry)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                entries.append(entry)
                added_any = True

            if raw_pages is not None:
                if page >= known_pages:
                    break
                page += 1
                continue

            if known_pages is not None:
                if page >= known_pages:
                    break
                page += 1
                continue
            if not page_entries or not added_any:
                break
            if page >= self.MAX_FALLBACK_PAGES:
                logger.warning(
                    "Checkfront booking/index fallback pagination stopped at the %d-page cap (%d entries)",
                    self.MAX_FALLBACK_PAGES,
                    len(entries),
                )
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
