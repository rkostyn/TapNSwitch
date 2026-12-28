"""TripWorks REST client. Each Venue has its own host; the key is a bearer token."""
from typing import Any

from app.integrations.public_http import PublicUrlError, public_client
from app.logger import get_logger

logger = get_logger(__name__)


class TripworksApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class TripworksApiClient:
    def __init__(self, *, base_url: str, api_key: str):
        base = base_url.strip().rstrip("/")
        if base.endswith("/rest"):
            base = base[: -len("/rest")]
        self._base_url = base
        self._api_key = api_key.strip()

    @classmethod
    def from_account(cls, account) -> "TripworksApiClient | None":
        if not account or account.system != "tripworks" or not account.api_configured:
            return None
        return cls(base_url=account.api_url, api_key=account.api_secret)

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        try:
            async with public_client() as client:
                response = await client.get(url, params=params, headers=self._headers())
        except PublicUrlError as exc:
            raise TripworksApiError(str(exc)) from exc
        if response.is_redirect:
            raise TripworksApiError("TripWorks redirected the request. Check the API URL")
        if response.status_code == 401:
            raise TripworksApiError("TripWorks refused the API key", status_code=401)
        if response.status_code == 403:
            raise TripworksApiError(
                "The TripWorks API key needs Bookings Read and Manifest Read",
                status_code=403,
            )
        if response.status_code >= 400:
            logger.warning("TripWorks API %s failed: %s", path, response.status_code)
            raise TripworksApiError(
                f"TripWorks API request failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise TripworksApiError("TripWorks API returned an unexpected response") from exc
        if not isinstance(payload, dict):
            raise TripworksApiError("TripWorks API returned an unexpected response")
        if payload.get("success") is False:
            message = payload.get("message") or "TripWorks API returned an error"
            raise TripworksApiError(str(message))
        return payload

    async def list_manifest(self, *, on_date: str) -> list[dict[str, Any]]:
        """Every trip order on ``on_date`` (YYYY-MM-DD), following the manifest cursor."""
        orders: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(40):
            params: dict[str, Any] = {"date": on_date, "per_page": 25}
            if cursor:
                params["cursor"] = cursor
            payload = await self._get("/rest/manifest", params=params)
            manifest = payload.get("manifest") or {}
            page = manifest.get("trip_orders") if isinstance(manifest, dict) else None
            if isinstance(page, list):
                orders.extend(row for row in page if isinstance(row, dict))
            if not payload.get("has_more"):
                return orders
            cursor = payload.get("next_cursor")
            if not cursor:
                return orders
        logger.warning("TripWorks manifest for %s stopped after 40 pages", on_date)
        return orders
