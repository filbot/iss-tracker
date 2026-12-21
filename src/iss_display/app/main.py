"""Main application entry point for the ISS Tracker LCD Display."""

from __future__ import annotations

import argparse
import dataclasses
import gc
import logging
import os
import sys
import time
import signal
from collections import deque
from typing import Sequence, Optional
import threading

from iss_display.config import Settings
from iss_display.display.lcd_driver import LcdDisplay
from iss_display.data.iss_client import ISSClient, ISSFix
from iss_display.data.iss_tracker import ISSTracker
from iss_display.data.astros_client import AstrosClient
from iss_display.systemd import sd_notify

try:
    import RPi.GPIO as GPIO
    _HW_AVAILABLE = True
except ImportError:
    _HW_AVAILABLE = False

logger = logging.getLogger(__name__)

# Render thread: consider stuck if no heartbeat for this long
_RENDER_STALE_SEC = 10.0

# Periodic GC: collect cyclic references from requests/SSL without
# leaving GC enabled (which would trigger unpredictable collections
# during render-critical sections).
_GC_INTERVAL_SEC = 1800.0  # 30 minutes


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


class ViewToggle:
    """Polls a GPIO toggle switch to determine the active display view.

    OFF (HIGH / open, pulled up) = ISS tracker view
    ON (LOW / closed to GND) = Crew view

    An unwired pin reads the same as an open switch, so a build with no
    switch stays on the ISS view. invert=True swaps the two positions, for
    a mounted switch whose closed position should show the ISS view.
    In preview mode (no GPIO), defaults to ISS view.
    """

    ISS_VIEW = 0
    CREW_VIEW = 1

    def __init__(self, gpio_pin: int, preview_mode: bool, invert: bool = False):
        self._pin = gpio_pin
        self._preview = preview_mode
        self._invert = invert
        self._current_view = self.ISS_VIEW
        self._prev_view = self.ISS_VIEW

        if not preview_mode and _HW_AVAILABLE:
            # GPIO.setmode already called by ST7796S._init_gpio() before us
            GPIO.setup(self._pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
            logger.info(
                "Toggle switch initialized on GPIO %d%s",
                self._pin, " (inverted)" if invert else "",
            )
        else:
            logger.info("Toggle switch: preview mode, defaulting to ISS view")

    def poll(self) -> int:
        """Read the current switch position. Call from main loop (~100ms)."""
        self._prev_view = self._current_view

        if self._preview or not _HW_AVAILABLE:
            return self._current_view

        try:
            pin_state = GPIO.input(self._pin)
            # HIGH (1) = switch open or absent, pulled up = ISS view
            # LOW (0) = switch closed to GND = Crew view
            # invert swaps the two.
            switch_open = bool(pin_state)
            self._current_view = (
                self.ISS_VIEW if switch_open != self._invert else self.CREW_VIEW
            )
        except Exception as e:
            logger.warning("Toggle switch read failed: %s", e)

        return self._current_view

    def view_changed(self) -> bool:
        """True if the view changed on the last poll()."""
        return self._current_view != self._prev_view


class WatchdogPinger(threading.Thread):
    """Sends systemd watchdog pings on a fixed cadence, conditioned on
    main-loop and renderer health.

    Pinging from a dedicated thread decouples watchdog liveness from any
    transient stall in the main loop. The thread refuses to ping when the
    main loop or renderer thread is stale — that way systemd can recover
    a stuck process even if some thread is still alive enough to send pings.
    """

    PING_INTERVAL_SEC = 10.0
    STALE_THRESHOLD_SEC = 30.0

    def __init__(self, get_status):
        super().__init__(daemon=True, name="sd-watchdog")
        # Not named _stop: that would shadow Thread._stop(), which join()
        # and is_alive() call internally.
        self._stop_evt = threading.Event()
        # callable returning (main_loop_age_sec, render_age_sec)
        self._get_status = get_status

    def run(self) -> None:
        while not self._stop_evt.wait(self.PING_INTERVAL_SEC):
            try:
                main_age, render_age = self._get_status()
            except Exception:
                logger.exception("Watchdog status callback failed")
                continue
            if main_age < self.STALE_THRESHOLD_SEC and render_age < self.STALE_THRESHOLD_SEC:
                sd_notify("WATCHDOG=1")
            else:
                logger.critical(
                    "Skipping watchdog ping: main_age=%.1fs render_age=%.1fs",
                    main_age, render_age,
                )

    def stop(self) -> None:
        self._stop_evt.set()


class HudComposer(threading.Thread):
    """Background thread that composes HUD bars off the render-thread critical path.

    Composition is glyph-atlas numpy pastes (~1 ms) — the old PIL text
    rendering held the GIL for ~30 ms per pass, which stalled the render
    thread mid-frame once per tick and read as a rhythmic rotation hitch.

    Pacing: wakes every ``min_render_interval_sec`` (theme.toml), in step
    with the wall clock, so at the default 1 s the clock and countdown in
    the HUD change exactly once a second and never skip or repeat one. The
    render thread polls per-bar version counters on LcdDisplay and
    transmits only the bars whose version has advanced.
    """

    def __init__(self, lcd_display: LcdDisplay):
        super().__init__(daemon=True, name="hud-composer")
        self._lcd = lcd_display
        self._running = True
        self._lock = threading.Lock()
        self._telemetry: Optional[ISSFix] = None  # None = no fix yet
        self._wakeup = threading.Event()
        self._interval = max(0.05, lcd_display._hud_min_render_interval)

    def set_telemetry(self, telemetry: Optional[ISSFix]) -> None:
        """Update the telemetry snapshot consumed by the next composer pass."""
        with self._lock:
            self._telemetry = telemetry

    def stop(self) -> None:
        self._running = False
        self._wakeup.set()  # break out of any in-progress wait

    def run(self) -> None:
        while self._running:
            # Wait for the next interval boundary on the wall clock (plus a
            # hair, to be safely past it), or an explicit wake (stop).
            until_boundary = self._interval - (time.time() % self._interval)
            self._wakeup.wait(timeout=until_boundary + 0.01)
            self._wakeup.clear()
            if not self._running:
                return
            with self._lock:
                telemetry = self._telemetry
            try:
                top_b, bot_b, key = self._lcd.render_hud_bytes(telemetry)
                self._lcd.apply_hud_bytes(top_b, bot_b, key)
            except Exception:
                logger.exception("HudComposer render failed; will retry next tick")


class DisplayRenderer(threading.Thread):
    """Dedicated thread for smooth globe rotation rendering.

    Isolates all display I/O (SPI writes, GPIO) from the main thread so that
    housekeeping work (GC, watchdog, telemetry fetching) cannot delay frame
    delivery.  Uses globe-frame-aligned sleep to wake up within ~2 ms of each
    frame transition rather than a fixed-interval poll.
    """

    def __init__(self, lcd_display: LcdDisplay):
        super().__init__(daemon=True, name="display-renderer")
        self._lcd = lcd_display
        self._running = True
        self._lock = threading.Lock()
        self._telemetry: Optional[ISSFix] = None
        self.heartbeat: float = time.monotonic()
        self._consecutive_errors = 0
        self._active_view: int = ViewToggle.ISS_VIEW
        self._crew_data = None
        self._crew_rendered = False
        self._crew_age_label: Optional[str] = None
        # Optional frame-time ring buffer (enabled by ISS_PERF_LOG=1).
        # Stores last 256 ISS-frame render durations in milliseconds.
        # Histogram is only formatted on demand to avoid eating the savings.
        self._perf_enabled = os.getenv("ISS_PERF_LOG", "").lower() in ("1", "true", "yes")
        self._frame_durations_ms: Optional[deque] = (
            deque(maxlen=256) if self._perf_enabled else None
        )

    def set_telemetry(self, telemetry: Optional[ISSFix]):
        """Update the telemetry snapshot read by the render loop (None = no fix yet)."""
        with self._lock:
            self._telemetry = telemetry

    def set_view(self, view: int):
        """Set the active view (called from main thread).

        Owns the full-frame resync on transitions back to ISS view, so the
        renderer is self-consistent and the main loop doesn't need to know
        about LcdDisplay internals.
        """
        with self._lock:
            if view != self._active_view:
                self._active_view = view
                self._crew_rendered = False
                if view == ViewToggle.CREW_VIEW:
                    self._lcd.invalidate_crew_cache()
                else:
                    # Switching back to ISS view: force a full frame to
                    # resync the display with the globe buffer (the crew
                    # view clobbered _frame_buf with text pixels).
                    self._lcd.force_full_frame()

    def set_crew_data(self, data):
        """Update the crew data snapshot for the crew view."""
        with self._lock:
            if data is not self._crew_data:
                self._crew_data = data
                self._crew_rendered = False

    def stop(self):
        self._running = False

    def dump_perf_stats(self) -> None:
        """Log p50/p95/p99/max frame-render durations from the ring buffer.

        No-op unless ISS_PERF_LOG=1. Snapshots the deque so concurrent appends
        don't change percentiles mid-computation.
        """
        if self._frame_durations_ms is None:
            return
        samples = sorted(self._frame_durations_ms)
        if not samples:
            logger.info("Frame-time stats: no samples yet")
            return
        n = len(samples)

        def pct(p):
            return samples[min(n - 1, int(n * p))]

        logger.info(
            "Frame-time stats (n=%d, ms): p50=%.1f p95=%.1f p99=%.1f max=%.1f",
            n, pct(0.50), pct(0.95), pct(0.99), samples[-1],
        )

    def run(self):
        lcd = self._lcd
        frame_period = lcd._rotation_period / lcd.num_frames
        self.heartbeat = time.monotonic()  # constructed some seconds before start()

        while self._running:
            try:
                with self._lock:
                    active_view = self._active_view

                if active_view == ViewToggle.ISS_VIEW:
                    self._run_iss_frame(lcd, frame_period)
                else:
                    self._run_crew_frame(lcd)
            except (SystemExit, KeyboardInterrupt):
                raise
            except Exception:
                self._consecutive_errors += 1
                logger.exception(
                    "Unhandled error in render loop (%dx)", self._consecutive_errors
                )
                self._handle_render_error(lcd)
            finally:
                # Heartbeat must update on every iteration, including error paths,
                # or the main loop's stale-render detector will fire spuriously
                # during long error loops.
                self.heartbeat = time.monotonic()

    def _run_iss_frame(self, lcd, frame_period):
        """Render one ISS globe frame with precise timing."""
        # Sleep to the next globe frame boundary. No busy-wait for sub-ms
        # alignment: the panel has no TE sync and the SPI write itself takes
        # 17+ ms, so the spin only burned CPU on a thermally throttled Pi.
        elapsed = time.monotonic() - lcd._rotation_start_time
        time.sleep(frame_period - (elapsed % frame_period))

        # Read latest telemetry (brief lock)
        with self._lock:
            telemetry = self._telemetry

        # Render even with no fix yet: the globe keeps turning, with no
        # marker and a NO LINK HUD.
        try:
            if self._frame_durations_ms is not None:
                t_start = time.perf_counter()
                lcd.update_with_telemetry(telemetry)
                self._frame_durations_ms.append((time.perf_counter() - t_start) * 1000.0)
            else:
                lcd.update_with_telemetry(telemetry)
            self._consecutive_errors = 0
        except Exception as e:
            self._consecutive_errors += 1
            logger.error(f"Render error ({self._consecutive_errors}x): {e}")
            self._handle_render_error(lcd)

    def _run_crew_frame(self, lcd):
        """Render the crew view (static, re-render only when something changes).

        Redraws on a view switch, on new crew data, and when the footer's
        data-age text ticks over (once a minute). With no crew data yet it
        draws the NO DATA screen instead of leaving the last globe frame up.
        """
        with self._lock:
            crew_data = self._crew_data
            rendered = self._crew_rendered
        age_label = lcd.crew_age_label(crew_data)

        if not rendered or age_label != self._crew_age_label:
            try:
                lcd.render_crew_view(crew_data)
                self._crew_age_label = age_label
                with self._lock:
                    # Identity check: only mark rendered if no invalidation
                    # (set_view / set_crew_data) fired during the render.
                    # Otherwise we'd clobber the invalidation and show stale
                    # data until the next view toggle.
                    if self._crew_data is crew_data:
                        self._crew_rendered = True
                self._consecutive_errors = 0
            except Exception as e:
                self._consecutive_errors += 1
                logger.error(f"Crew render error ({self._consecutive_errors}x): {e}")
                self._handle_render_error(lcd)

        # No animation — sleep, wake to check for view/data change
        time.sleep(0.1)

    def _handle_render_error(self, lcd):
        """Handle consecutive render errors with escalating recovery."""
        if self._consecutive_errors >= _EXIT_AFTER_ERRORS:
            logger.critical(
                f"{self._consecutive_errors} consecutive render errors, "
                f"signalling main loop to exit for systemd restart"
            )
            # sys.exit() inside a thread only raises SystemExit in this thread;
            # it does not exit the process. Set the running flag so the main
            # loop's renderer.is_alive() check exits cleanly via sys.exit(1).
            self._running = False
            return
        if self._consecutive_errors >= _REINIT_AFTER_ERRORS:
            logger.warning(
                f"{self._consecutive_errors} consecutive errors, "
                f"attempting display re-init"
            )
            try:
                lcd.reinit()
            except Exception as reinit_err:
                logger.error(f"Display re-init failed: {reinit_err}")


# How long startup waits for the first ISS position before drawing without
# one. With cached orbital elements there is no wait at all. Without them
# this is long enough for a healthy download, so a normal first start never
# flashes NO LINK, and short enough that a dead network barely delays the
# first frame.
_FIRST_FIX_GRACE_SEC = 3.0


def run_loop(settings: Settings) -> None:
    running = True

    def signal_handler(sig, frame):
        nonlocal running
        logger.info("Shutdown signal received.")
        running = False

    # Installed before the display is touched, so a stop at any point during
    # startup still reaches the cleanup below and shuts the panel down.
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    driver = LcdDisplay(settings)
    tracker = ISSTracker(ISSClient(settings), settings.state_dir / "iss_elements.json",
                         home=settings.home)
    astros_client = AstrosClient()
    renderer = DisplayRenderer(driver)
    hud_composer = HudComposer(driver)
    watchdog: Optional[WatchdogPinger] = None

    # SIGUSR1 dumps current frame-time percentiles (no-op unless ISS_PERF_LOG=1).
    # Useful for live profiling: `kill -USR1 <pid>` after running a while.
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda *_: renderer.dump_perf_stats())

    try:
        # Both clients fetch on their own threads, so nothing here waits on
        # the network beyond the short grace period below.
        tracker.start()
        astros_client.start()

        # Toggle switch: GPIO input, or preview mode fallback
        preview_mode = settings.preview_only or not _HW_AVAILABLE
        toggle = ViewToggle(settings.gpio_toggle, preview_mode, settings.toggle_invert)

        # Disable automatic GC to prevent unpredictable stop-the-world pauses
        # that block ALL threads (including the render thread) via the GIL.
        # With pre-allocated arrays, reference counting handles most cleanup.
        gc.disable()
        gc.collect()  # one clean sweep before starting
        # Move everything alive after startup (modules, frame cache, fonts) into
        # the permanent generation, so the periodic collect below only scans
        # objects created since.
        gc.freeze()
        logger.info("Automatic GC disabled")
        last_gc_time = time.monotonic()

        if not tracker.wait_for_first_fix(_FIRST_FIX_GRACE_SEC):
            logger.warning("No ISS position yet; showing NO LINK until orbital "
                           "elements arrive and the clock is synchronised")
        telemetry = tracker.get_telemetry()
        if telemetry is not None:
            logger.info("ISS position: Lat %.2f, Lon %.2f (elements refreshed %.0f min ago)",
                        telemetry.latitude, telemetry.longitude, telemetry.data_age_sec / 60)
        renderer.set_telemetry(telemetry)
        hud_composer.set_telemetry(telemetry)

        # Synchronous initial HUD render so the first frame on the display
        # has correct HUD bytes — the render thread starts immediately and
        # the composer's first scheduled wakeup is up to a full interval away.
        try:
            top_b, bot_b, key = driver.render_hud_bytes(telemetry)
            driver.apply_hud_bytes(top_b, bot_b, key)
        except Exception:
            logger.exception("Initial HUD render failed; first frames may show blank HUD")

        # Read toggle state BEFORE starting renderer to avoid ISS view flash
        initial_view = toggle.poll()
        if initial_view == ViewToggle.CREW_VIEW:
            renderer.set_view(ViewToggle.CREW_VIEW)
            crew_data = astros_client.get_astros()
            renderer.set_crew_data(crew_data)
            logger.info("Starting in CREW view")

        logger.info("Starting ISS Tracker Display Loop...")
        hud_composer.start()
        renderer.start()

        # Start watchdog pinger thread. It pings every 10s only if both the
        # main loop and render thread are fresh — so a hung main loop or a
        # silently-dead renderer will let systemd time us out and restart.
        last_main_tick = time.monotonic()
        last_thread_check = last_main_tick

        def _watchdog_status():
            now = time.monotonic()
            return (now - last_main_tick, now - renderer.heartbeat)

        watchdog = WatchdogPinger(_watchdog_status)
        watchdog.start()

        sd_notify("READY=1")

        while running:
            last_main_tick = time.monotonic()

            # Poll toggle switch
            current_view = toggle.poll()

            if toggle.view_changed():
                view_name = "ISS" if current_view == ViewToggle.ISS_VIEW else "CREW"
                logger.info("View switched to %s", view_name)
                renderer.set_view(current_view)

            # Always keep ISS telemetry flowing (even in crew view)
            telemetry = tracker.get_telemetry()
            renderer.set_telemetry(telemetry)
            hud_composer.set_telemetry(telemetry)

            # Feed crew data to renderer when in crew view. get_astros() is a
            # non-blocking cache read; the background fetcher refreshes it.
            if current_view == ViewToggle.CREW_VIEW:
                crew_data = astros_client.get_astros()
                if crew_data is not None:
                    renderer.set_crew_data(crew_data)

            now_mono = time.monotonic()

            # Render thread health, every tick: the renderer stops itself
            # after repeated SPI failures, and the screen stays frozen until
            # this exits for a systemd restart.
            if not renderer.is_alive():
                logger.critical("Render thread died, exiting for systemd restart")
                sys.exit(1)
            if now_mono - renderer.heartbeat > _RENDER_STALE_SEC:
                logger.critical("Render thread stuck, exiting for systemd restart")
                sys.exit(1)

            # Check fetch thread health every 30 seconds
            if now_mono - last_thread_check > 30.0:
                last_thread_check = now_mono
                tracker.restart_if_needed()

            # Periodic GC: collect cyclic references leaked by requests/SSL.
            # Measured: ~7k objects per 30-min interval. Auto-GC stays disabled
            # to avoid per-allocation pauses on the render path; collection is
            # batched here. The pause is GIL-wide regardless of which thread
            # initiates it, so moving it off the main loop would not reduce
            # the stop-the-world duration.
            if now_mono - last_gc_time > _GC_INTERVAL_SEC:
                last_gc_time = now_mono
                collected = gc.collect()
                if collected > 0:
                    logger.info("GC collected %d objects", collected)

            time.sleep(0.100)

    finally:
        gc.enable()
        logger.info("Cleaning up...")
        sd_notify("STOPPING=1")
        if watchdog is not None:
            watchdog.stop()
        renderer.dump_perf_stats()
        renderer.stop()
        hud_composer.stop()
        for thread in (renderer, hud_composer):
            if thread.is_alive():
                thread.join(timeout=2.0)
        tracker.stop()
        astros_client.stop()
        driver.close()
        logger.info("Done.")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ISS Tracker LCD Display")
    parser.add_argument(
        "--preview-only", action="store_true",
        help="Force preview rendering even if hardware is available"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    settings = Settings.load()

    # Override preview_only from CLI if set
    if args.preview_only:
        settings = dataclasses.replace(settings, preview_only=True)

    configure_logging(settings.log_level)
    run_loop(settings)


if __name__ == "__main__":
    main()
