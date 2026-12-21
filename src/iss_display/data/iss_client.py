"""Downloads the ISS's orbital elements."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Optional, Tuple

import requests

from iss_display.config import Settings
from iss_display.data.orbit import Orbit, OrbitError

logger = logging.getLogger(__name__)

# Tried after the configured source. A different operator on a different
# network, so one outage rarely takes out both.
_FALLBACK_URL = "https://api.wheretheiss.at/v1/satellites/25544/tles"

# Per-request timeouts: (connect_timeout, read_timeout) in seconds.
# The connect timeout must tolerate a degraded path: a PMTU black hole
# (seen Dec 2026, upstream path MTU 1492 vs wlan0's 1500) stretches the
# TLS handshake to 8-15 s via retransmissions. Failing fast on that turns
# a slow link into no data at all.
_TIMEOUT = (20, 10)


class ISSFetchError(Exception):
    """Raised when every source has failed."""


@dataclass
class ISSFix:
    latitude: float
    longitude: float
    altitude_km: float
    velocity_kmh: float
    data_age_sec: float = 0.0   # Seconds since the orbital elements were last refreshed
    # When the ISS next rises above the home location and sets again, as
    # Unix times; rise is in the past while a pass is under way. None with
    # no home location set, or no pass in the next few days.
    next_pass: Optional[Tuple[float, float]] = None


@dataclass(frozen=True)
class FetchedElements:
    orbit: Orbit
    source: str                    # host the elements came from
    server_time: Optional[float]   # the server's clock (HTTP Date header), Unix time


class ISSClient:
    """Fetches the current ISS element set, trying each source in turn."""

    def __init__(self, settings: Settings) -> None:
        self._urls = list(dict.fromkeys([settings.iss_tle_url, _FALLBACK_URL]))
        self._session = requests.Session()

    def reset_session(self) -> None:
        """Close and recreate the HTTP session (clears stale connection pool)."""
        try:
            self._session.close()
        except Exception:
            logger.debug("ISS session close failed", exc_info=True)
        self._session = requests.Session()
        logger.debug("HTTP session recycled")

    def get_elements(self) -> FetchedElements:
        """Return the first valid element set, or raise ISSFetchError."""
        errors: list[str] = []
        for url in self._urls:
            host = url.split("/")[2] if "//" in url else url
            try:
                response = self._session.get(url, timeout=_TIMEOUT)
                response.raise_for_status()
                orbit = self._parse(response.text)
                return FetchedElements(orbit, host, _server_time(response))
            except Exception as e:
                logger.debug("Element source failed: %s: %s", host, e)
                errors.append(f"{host}: {e}")
        raise ISSFetchError("; ".join(errors))

    @staticmethod
    def _parse(body: str) -> Orbit:
        """Read an element set from plain TLE text (with or without a name
        line) or from JSON with line1/line2 fields."""
        body = body.strip()
        if body.startswith("{"):
            try:
                data = json.loads(body)
                line1, line2 = str(data["line1"]), str(data["line2"])
            except (ValueError, KeyError, TypeError) as e:
                raise OrbitError(f"no element set in JSON response: {e}") from e
        else:
            lines = [ln.strip() for ln in body.splitlines()]
            line1 = next((ln for ln in lines if ln.startswith("1 ")), "")
            line2 = next((ln for ln in lines if ln.startswith("2 ")), "")
            if not (line1 and line2):
                raise OrbitError(f"no element set in response: {body[:60]!r}")
        return Orbit(line1, line2)


def _server_time(response) -> Optional[float]:
    try:
        return parsedate_to_datetime(response.headers["Date"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


__all__ = ["FetchedElements", "ISSClient", "ISSFetchError", "ISSFix"]
