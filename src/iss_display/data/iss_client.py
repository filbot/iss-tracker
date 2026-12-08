"""Minimal ISS telemetry client."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import requests

from iss_display.config import Settings

logger = logging.getLogger(__name__)

# The only fallback after the primary is N2YO, added in _build_api_list()
# when a key is configured. open-notify.org is not used: it is HTTP-only,
# returns no altitude or velocity, and has been unreliably reachable since
# early 2026.

# N2YO ISS position endpoint.  Observer coords 0/0/0 are ignored when only
# the satellite geocoords (satlatitude/satlongitude/sataltitude) are consumed.
_N2YO_URL = "https://api.n2yo.com/rest/v1/satellite/positions/25544/0/0/0/1/?apiKey={key}"

# Per-request timeouts: (connect_timeout, read_timeout) in seconds.
# The connect timeout must tolerate a degraded path: a PMTU black hole
# (seen Dec 2026, upstream path MTU 1492 vs wlan0's 1500) stretches the
# TLS handshake to 8-15 s via retransmissions. Failing fast on that turns
# a slow link into no data at all.
_TIMEOUT = (20, 10)


class ISSFetchError(Exception):
    """Raised when all APIs in the chain have failed."""


@dataclass
class ISSFix:
    latitude: float
    longitude: float
    altitude_km: Optional[float]
    velocity_kmh: Optional[float]
    timestamp: float
    data_age_sec: float = 0.0              # Seconds since last successful API fetch


class ISSClient:
    """Fetches the latest ISS position from a single API call."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._session = requests.Session()

    def reset_session(self) -> None:
        """Close and recreate the HTTP session (clears stale connection pool)."""
        try:
            self._session.close()
        except Exception:
            logger.debug("ISS session close failed", exc_info=True)
        self._session = requests.Session()
        logger.debug("HTTP session recycled")

    def _build_api_list(self) -> list[str]:
        """Return the ordered list of URLs to try, including optional N2YO."""
        urls = [self._settings.iss_api_url]
        if self._settings.n2yo_api_key:
            urls.append(_N2YO_URL.format(key=self._settings.n2yo_api_key))
        return urls

    def get_fix(self) -> ISSFix:
        """Try each API in sequence and return the first successful result.

        Raises ISSFetchError if all APIs fail, allowing the caller to handle
        backoff and caching decisions.
        """
        errors: list[str] = []

        for api_url in self._build_api_list():
            try:
                response = self._session.get(api_url, timeout=_TIMEOUT)
                response.raise_for_status()
                return self._parse_response(response.json())
            except Exception as e:
                # requests repeats the URL in its error text, so scrub the
                # N2YO key from both before anything reaches the journal.
                error = self._redact(f"{api_url}: {e}")
                logger.debug("API failed: %s", error)
                errors.append(error)

        raise ISSFetchError("; ".join(errors))

    def _redact(self, text: str) -> str:
        key = self._settings.n2yo_api_key
        return text.replace(key, "***") if key else text

    def _parse_response(self, data: dict) -> ISSFix:
        if not isinstance(data, dict):
            raise ISSFetchError(f"expected JSON object, got {type(data).__name__}")

        try:
            # N2YO: {"positions": [{"satlatitude": ..., "satlongitude": ..., ...}]}
            if "positions" in data:
                positions = data["positions"]
                if not isinstance(positions, list) or not positions:
                    raise ISSFetchError("N2YO response: 'positions' is empty or not a list")
                pos = positions[0]
                return ISSFix(
                    latitude=float(pos["satlatitude"]),
                    longitude=float(pos["satlongitude"]),
                    altitude_km=_coerce_optional(pos.get("sataltitude")),
                    velocity_kmh=None,  # N2YO does not provide velocity
                    timestamp=float(pos.get("timestamp", 0.0)),
                )

            # open-notify.org legacy format (kept for any custom ISS_API_URL that uses it)
            if "iss_position" in data:
                iss_pos = data["iss_position"]
                return ISSFix(
                    latitude=float(iss_pos["latitude"]),
                    longitude=float(iss_pos["longitude"]),
                    altitude_km=None,
                    velocity_kmh=None,
                    timestamp=float(data.get("timestamp", 0.0)),
                )

            # wheretheiss.at: {"latitude": ..., "longitude": ..., "altitude": ..., "velocity": ..., "timestamp": ...}
            return ISSFix(
                latitude=float(data["latitude"]),
                longitude=float(data["longitude"]),
                altitude_km=_coerce_optional(data.get("altitude")),
                velocity_kmh=_coerce_optional(data.get("velocity")),
                timestamp=float(data.get("timestamp", 0.0)),
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ISSFetchError(f"malformed response: {e}") from e


def _coerce_optional(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


__all__ = ["ISSClient", "ISSFetchError", "ISSFix"]
