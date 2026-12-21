"""Client for the People in Space API (corquaid/international-space-station-APIs)."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import List, Optional

import requests

logger = logging.getLogger(__name__)

_ASTROS_URL = "https://corquaid.github.io/international-space-station-APIs/JSON/people-in-space.json"
_TIMEOUT = (3.05, 8)
_REFRESH_INTERVAL = 300.0  # 5 minutes
_RETRY_AFTER_FAILURE = 60.0  # back off to this cadence after a failed fetch


@dataclass(frozen=True)
class CrewMember:
    name: str
    craft: str  # the vehicle they launched on, e.g. "Crew-13 Dragon"
    on_iss: Optional[bool] = None  # None when the feed doesn't say

    @property
    def location(self) -> str:
        """Where this person is, for grouping: ISS, TIANGONG, or their craft.

        The feed only flags the ISS. Everyone else who flew up on a Shenzhou
        is on Tiangong; anything else is a free-flying craft, grouped under
        its own name.
        """
        if self.on_iss:
            return "ISS"
        if self.craft.upper().startswith("SHENZHOU"):
            return "TIANGONG"
        return self.craft.upper()


@dataclass(frozen=True)
class AstrosData:
    count: int
    crew: List[CrewMember]
    timestamp: float
    expedition: Optional[int] = None  # current ISS expedition number
    # Monotonic fetch time, for showing data age. The wall clock can't be
    # used: the Pi has no RTC and steps its clock after boot.
    fetched_mono: float = field(default_factory=time.monotonic)


class AstrosClient:
    """Fetches current astronauts in space from corquaid/international-space-station-APIs.

    Runs a background thread that refreshes every ~5 minutes.  Callers use
    ``get_astros()`` for an instant, non-blocking read of the cached value —
    no network I/O happens on the calling thread.
    """

    def __init__(self):
        self._session = requests.Session()
        self._lock = threading.Lock()
        self._cached: Optional[AstrosData] = None
        self._last_fetch: float = 0.0
        self._consecutive_failures: int = 0

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Do one synchronous fetch and start the background refresh thread."""
        self._do_fetch()
        self._thread = threading.Thread(
            target=self._fetch_loop, name="astros-fetch", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def get_astros(self) -> Optional[AstrosData]:
        """Return the most recent cached crew data without blocking on I/O."""
        with self._lock:
            return self._cached

    def reset_session(self) -> None:
        """Close and recreate the HTTP session."""
        try:
            self._session.close()
        except Exception:
            logger.debug("Astros session close failed", exc_info=True)
        self._session = requests.Session()

    def _do_fetch(self) -> None:
        """Single fetch attempt; updates cache on success, leaves it on failure."""
        try:
            resp = self._session.get(_ASTROS_URL, timeout=_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()

            if not isinstance(data, dict):
                raise ValueError(f"expected JSON object, got {type(data).__name__}")
            people = data.get("people", [])
            if not isinstance(people, list):
                raise ValueError("'people' is not a list")

            crew = []
            for p in people:
                if not isinstance(p, dict) or "name" not in p or "spacecraft" not in p:
                    raise ValueError(f"malformed crew entry: {p!r}")
                on_iss = p.get("iss")
                crew.append(CrewMember(
                    name=str(p["name"]),
                    craft=str(p["spacecraft"]),
                    on_iss=on_iss if isinstance(on_iss, bool) else None,
                ))

            expedition = data.get("iss_expedition")
            new_data = AstrosData(
                count=data.get("number", len(crew)),
                crew=crew,
                timestamp=time.time(),
                expedition=expedition if isinstance(expedition, int) else None,
            )
            with self._lock:
                recovered_after = self._consecutive_failures
                self._cached = new_data
                self._last_fetch = time.monotonic()
                self._consecutive_failures = 0
            if recovered_after > 0:
                logger.info("Astros API recovered after %d failures", recovered_after)
            logger.debug("Fetched astros: %d people", new_data.count)
        except Exception as e:
            with self._lock:
                self._consecutive_failures += 1
                failures = self._consecutive_failures
            # First few failures log loud; after that, one per ~10 min
            # (retry cadence is 60s) so an extended outage doesn't churn
            # the journal on the SD card.
            if failures <= 3 or failures % 10 == 0:
                logger.warning("Astros API failed (%dx): %s", failures, e)

    def _fetch_loop(self) -> None:
        """Background loop that refreshes the cache periodically."""
        while not self._stop.is_set():
            with self._lock:
                failures = self._consecutive_failures
            interval = _RETRY_AFTER_FAILURE if failures > 0 else _REFRESH_INTERVAL
            # wait() returns True if stopped, False on timeout — exit on stop
            if self._stop.wait(interval):
                return
            try:
                self._do_fetch()
            except Exception:
                # _do_fetch should already swallow errors, but guard the loop.
                logger.exception("Unhandled error in astros fetch loop")


__all__ = ["AstrosClient", "AstrosData", "CrewMember"]
