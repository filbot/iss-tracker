"""Tracks the ISS: keeps its orbital elements fresh and computes where it is."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

from iss_display.data.iss_client import ISSClient, ISSFetchError, ISSFix
from iss_display.data.orbit import Orbit, OrbitError
from iss_display.systemd import clock_synchronized

logger = logging.getLogger(__name__)

# How often to download fresh elements. New sets are published a few times
# a day and one stays accurate for days, so this is generous; the source
# asks clients not to poll faster.
_REFRESH_SEC = 2 * 3600.0

# After a failed download, retry at 30 s, doubling up to the cap. With
# nothing to show yet the retries stay quick; with elements in hand there
# is no hurry, since the ones we have are still good.
_BACKOFF_BASE = 30.0
_BACKOFF_MAX = 900.0
_BACKOFF_MAX_NO_ELEMENTS = 60.0

# While the clock can't be trusted, download again this often: each
# response's Date header is another chance to confirm the clock.
_UNSYNCED_RECHECK_SEC = 300.0

# The clock counts as right if it agrees with a server's this closely.
# The ISS covers 7.7 km a second, so this bounds the error at about 1°.
_CLOCK_TOLERANCE_SEC = 15.0

# Refuse elements this old: a source serving them has stopped updating.
_MAX_EPOCH_AGE_SEC = 14 * 86400.0

# Fetch thread health: consider it wedged after 2 minutes without a loop
# heartbeat. A healthy loop beats at least every _HEARTBEAT_SEC while
# waiting, and a download can't outlast its timeouts (about a minute).
_THREAD_STALE_SEC = 120.0
_HEARTBEAT_SEC = 30.0


# With no pass found, look again this often (the search covers three days,
# so this only matters far enough north or south that the ISS never rises).
_PASS_RETRY_SEC = 3600.0


class PassPredictor:
    """Finds when the ISS next rises over one place, and remembers the
    answer until it is used up.

    A search costs about 25 ms, so it runs only when needed: the first
    time, when the pass it found has ended, and when new orbital elements
    arrive (which move a pass by a second or two at most).
    """

    def __init__(self, latitude: float, longitude: float):
        self.latitude = latitude
        self.longitude = longitude
        self._orbit: Optional[Orbit] = None   # private copy: see Orbit on threads
        self._pass: Optional[Tuple[float, float]] = None
        self._search_again_at = float("-inf")

    def next_pass(self, orbit: Orbit, now: float) -> Optional[Tuple[float, float]]:
        """(rise, set) of the current or next pass at time now, or None."""
        new_elements = self._orbit is None or self._orbit.line1 != orbit.line1
        if new_elements:
            self._orbit = Orbit(orbit.line1, orbit.line2)
        over = self._pass is not None and now > self._pass[1]
        retry = self._pass is None and now >= self._search_again_at
        if new_elements or over or retry:
            self._pass = self._orbit.next_pass(self.latitude, self.longitude, now)
            self._search_again_at = now + _PASS_RETRY_SEC
        return self._pass


class ISSTracker:
    """Computes the ISS position from orbital elements it keeps up to date.

    A background thread downloads the elements every couple of hours and
    saves them to disk, so a restart or a network outage of a few days
    doesn't interrupt the display. Positions are calculated on demand from
    the elements and the system clock.

    That makes the clock part of the answer. The Pi has no battery-backed
    clock and boots with a stale time until NTP corrects it, so nothing is
    reported until the clock is known to be right: either systemd says it
    has synchronised, or it agrees with a web server's Date header.
    """

    def __init__(self, client: ISSClient, cache_path: Optional[Path] = None,
                 clock_synced: Callable[[], bool] = clock_synchronized,
                 home: Optional[Tuple[float, float]] = None):
        self.client = client
        self._cache_path = cache_path
        self._clock_synced = clock_synced
        # Only get_telemetry's caller uses this, so it needs no lock
        self._passes = PassPredictor(*home) if home is not None else None

        self._lock = threading.Lock()
        self._orbit: Optional[Orbit] = None
        # When the elements were downloaded. Tracked on the monotonic clock,
        # which NTP steps can't disturb. Elements read from the cache only
        # have a wall-clock time, converted once the clock is trusted.
        self._fetched_mono: Optional[float] = None
        self._fetched_wall: Optional[float] = None
        self._cache_dirty = False

        self._clock_trusted = False
        self._clock_checked_at = float("-inf")
        self._clock_warned = False
        self._propagation_warned = False

        self._running = False
        self._thread: Optional[threading.Thread] = None
        # Interruptible sleep for the fetch loop (set by stop/restart)
        self._stop_evt = threading.Event()
        # Generation token: a restarted loop gets a new generation, so a
        # wedged thread that outlived its 2s join exits at its next check
        # instead of fetching alongside its replacement.
        self._generation = 0
        self._consecutive_failures = 0
        self._thread_heartbeat: float = 0.0

        self._load_cache()

    # ─── Lifecycle ────────────────────────────────────────────────────────

    def start(self):
        """Start the background refresh thread. Returns at once."""
        self._running = True
        self._thread_heartbeat = time.monotonic()
        self._generation += 1
        self._thread = threading.Thread(
            target=self._fetch_loop, args=(self._generation,),
            daemon=True, name="iss-elements",
        )
        self._thread.start()
        logger.info("ISS tracker started")

    def stop(self):
        """Stop the background thread."""
        self._running = False
        self._stop_evt.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        logger.info("ISS tracker stopped")

    def wait_for_first_fix(self, timeout: float) -> bool:
        """Block until a position is available or timeout passes.

        Startup uses this as a short grace period, so a healthy start never
        flashes NO LINK and a dead network delays the first frame by only
        the timeout. Returns immediately when cached elements are usable.
        """
        deadline = time.monotonic() + timeout
        while self.get_telemetry() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))
        return True

    def is_healthy(self) -> bool:
        """Check that the fetch thread is alive and its loop is turning.

        Deliberately says nothing about whether downloads succeed: stale
        elements mean the network or the source is down, which the loop
        already retries with backoff. Restarting the thread cannot fix either.
        """
        if self._thread is None or not self._thread.is_alive():
            return False
        return time.monotonic() - self._thread_heartbeat <= _THREAD_STALE_SEC

    def restart_if_needed(self) -> bool:
        """Restart the fetch thread if it has died or wedged. Returns True if restarted."""
        if self.is_healthy():
            return False
        logger.warning(
            "Fetch thread %s, restarting (failures=%d)",
            "wedged" if self._thread and self._thread.is_alive() else "died",
            self._consecutive_failures,
        )
        self._running = False
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._stop_evt.clear()
        self.client.reset_session()
        self.start()
        return True

    # ─── Position ─────────────────────────────────────────────────────────

    def get_telemetry(self) -> Optional[ISSFix]:
        """Where the ISS is right now (thread-safe, non-blocking, ~50 µs).

        Returns None without elements or without a trustworthy clock, so
        the display shows NO LINK instead of a confidently wrong position.
        """
        if not self._clock_ok():
            return None
        with self._lock:
            orbit = self._orbit
            if orbit is None:
                return None
            if self._fetched_mono is None:
                # Cached elements: place their download time on the
                # monotonic clock, now that the wall clock can be believed.
                age = max(0.0, time.time() - self._fetched_wall)
                self._fetched_mono = time.monotonic() - age
            age = time.monotonic() - self._fetched_mono
        now = time.time()
        try:
            point = orbit.subpoint(now)
            next_pass = self._passes.next_pass(orbit, now) if self._passes else None
        except OrbitError as e:
            if not self._propagation_warned:
                self._propagation_warned = True
                logger.warning("Can't compute a position from the current elements: %s", e)
            return None
        return ISSFix(
            latitude=point.latitude,
            longitude=point.longitude,
            altitude_km=point.altitude_km,
            velocity_kmh=point.velocity_kmh,
            data_age_sec=age,
            next_pass=next_pass,
        )

    def _clock_ok(self) -> bool:
        """True once the system clock is known to be right. Latches: after
        the first sync the clock only drifts by seconds a day, even through
        a long outage."""
        if self._clock_trusted:
            return True
        now = time.monotonic()
        if now - self._clock_checked_at >= 1.0:
            self._clock_checked_at = now
            if self._clock_synced():
                self._trust_clock("the system reports it synchronised")
        return self._clock_trusted

    def _trust_clock(self, reason: str) -> None:
        self._clock_trusted = True
        logger.info("System clock trusted: %s", reason)

    # ─── Refreshing the elements ──────────────────────────────────────────

    def _do_fetch(self) -> None:
        """Download the elements once and adopt them if they are usable."""
        try:
            fetched = self.client.get_elements()
            now_wall = time.time()

            if not self._clock_ok() and fetched.server_time is not None:
                offset = now_wall - fetched.server_time
                if abs(offset) <= _CLOCK_TOLERANCE_SEC:
                    self._trust_clock(f"it agrees with {fetched.source}")
                elif not self._clock_warned:
                    self._clock_warned = True
                    logger.warning(
                        "System clock is %+.0f s from %s's and not yet synchronised; "
                        "no ISS position until it is", offset, fetched.source,
                    )

            epoch_age = now_wall - fetched.orbit.epoch
            if self._clock_trusted and epoch_age > _MAX_EPOCH_AGE_SEC:
                raise ISSFetchError(
                    f"{fetched.source}: elements are {epoch_age / 86400:.0f} days old")

            with self._lock:
                first = self._orbit is None
                changed = first or fetched.orbit.line1 != self._orbit.line1
                self._orbit = fetched.orbit
                self._fetched_mono = time.monotonic()
                self._cache_dirty = True
            recovered_after = self._consecutive_failures
            self._consecutive_failures = 0
            self._propagation_warned = False
            self._save_cache()

            if recovered_after > 0:
                logger.info("Orbital elements refreshed after %d failed attempts", recovered_after)
            if changed:
                logger.info(
                    "%s orbital elements from %s%s",
                    "First" if first else "New", fetched.source,
                    f" (epoch {epoch_age / 3600:.1f} h ago)" if self._clock_trusted else "",
                )

        except ISSFetchError as e:
            self._consecutive_failures += 1
            # Decimate after the first few failures — a dead network otherwise
            # produces thousands of identical multi-line warnings.
            if self._consecutive_failures <= 3 or self._consecutive_failures % 20 == 0:
                detail = ("carrying on with the elements in hand"
                          if self._orbit is not None else "no position yet")
                logger.warning(
                    "Orbital element download failed (%dx), %s. Errors: %s",
                    self._consecutive_failures, detail, e,
                )

        except Exception:
            self._consecutive_failures += 1
            logger.exception("Orbital element download failed (%dx)", self._consecutive_failures)

    def _next_delay(self) -> float:
        """Seconds to wait after a download attempt before the next one."""
        if self._consecutive_failures > 0:
            cap = _BACKOFF_MAX if self._orbit is not None else _BACKOFF_MAX_NO_ELEMENTS
            # Clamp the exponent before raising: 2 ** failures is an
            # unbounded int that overflows float at ~1025 failures, which
            # once wedged this loop for good (Dec 2026).
            return min(_BACKOFF_BASE * (2 ** min(self._consecutive_failures - 1, 10)), cap)
        if not self._clock_trusted:
            return _UNSYNCED_RECHECK_SEC
        return _REFRESH_SEC

    def _initial_delay(self) -> float:
        """Seconds a newly started loop waits before its first download:
        none, unless cached elements are recent enough to make the next
        refresh not yet due (a restart shouldn't mean another request)."""
        if not self._clock_ok() or self._consecutive_failures > 0:
            return 0.0
        with self._lock:
            if self._orbit is None:
                return 0.0
            if self._fetched_mono is not None:
                age = time.monotonic() - self._fetched_mono
            else:
                age = time.time() - self._fetched_wall
        return _REFRESH_SEC - age if 0 <= age < _REFRESH_SEC else 0.0

    def _fetch_loop(self, generation: int):
        """Background loop: download, wait, repeat.

        Exits when stopped OR when superseded by a newer generation (a
        restart spawned a replacement while this thread was stuck).
        """
        def current() -> bool:
            return self._running and generation == self._generation

        delay = self._initial_delay()
        while current():
            try:
                # Wait in short slices so the heartbeat keeps beating
                # through a two-hour interval.
                deadline = time.monotonic() + delay
                while current():
                    self._thread_heartbeat = time.monotonic()
                    self._save_cache()  # catches the clock becoming trusted
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._stop_evt.wait(min(remaining, _HEARTBEAT_SEC))
                if not current():
                    break
                self._do_fetch()
                self._thread_heartbeat = time.monotonic()
                delay = self._next_delay()
            except Exception:
                logger.exception("Unexpected error in fetch loop")
                delay = 5.0

    # ─── Disk cache ───────────────────────────────────────────────────────

    def _load_cache(self) -> None:
        if self._cache_path is None:
            return
        try:
            data = json.loads(self._cache_path.read_text())
            orbit = Orbit(data["line1"], data["line2"])
            fetched_wall = float(data["fetched_at"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning("Ignoring unreadable element cache %s: %s", self._cache_path, e)
            return
        self._orbit = orbit
        self._fetched_wall = fetched_wall
        logger.info("Loaded cached orbital elements from %s", self._cache_path)

    def _save_cache(self) -> None:
        """Write the elements to disk if they changed. Waits for a trusted
        clock, because the file records when they were downloaded."""
        if self._cache_path is None or not self._cache_dirty or not self._clock_trusted:
            return
        with self._lock:
            orbit = self._orbit
            fetched_wall = time.time() - (time.monotonic() - self._fetched_mono)
            self._cache_dirty = False
        try:
            tmp = self._cache_path.with_name(self._cache_path.name + ".tmp")
            tmp.write_text(json.dumps({
                "line1": orbit.line1, "line2": orbit.line2, "fetched_at": fetched_wall,
            }) + "\n")
            os.replace(tmp, self._cache_path)
        except OSError as e:
            logger.warning("Couldn't save the element cache: %s", e)


__all__ = ["ISSTracker"]
