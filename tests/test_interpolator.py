"""Tests for ISSOrbitInterpolator timing and dead-reckoning behavior."""

from types import SimpleNamespace

import pytest

from iss_display.app import main
from iss_display.app.main import ISSOrbitInterpolator
from iss_display.data.iss_client import ISSFetchError, ISSFix


class FakeClient:
    """Returns queued fixes (or raises queued errors) from get_fix()."""

    def __init__(self):
        self.queue = []

    def get_fix(self):
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def reset_session(self):
        pass


@pytest.fixture
def clock(monkeypatch):
    """Controllable monotonic and wall clocks patched into main.time."""
    c = SimpleNamespace(mono=1000.0, wall=1_700_000_000.0)
    monkeypatch.setattr(main, "time", SimpleNamespace(
        monotonic=lambda: c.mono,
        time=lambda: c.wall,
        sleep=lambda _s: None,
    ))
    return c


def fix(lat, lon):
    return ISSFix(latitude=lat, longitude=lon, altitude_km=420.0,
                  velocity_kmh=27600.0, timestamp=0.0)


def test_data_age_ignores_wall_clock_steps(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    client.queue.append(fix(10.0, 20.0))
    interp._do_fetch()

    # NTP steps the wall clock forward 40 minutes; only 10s really passed.
    clock.wall += 2400
    clock.mono += 10

    assert interp.get_telemetry().data_age_sec == pytest.approx(10.0)


def test_no_fix_returns_none_until_first_fetch(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    client.queue.append(ISSFetchError("network down"))
    interp._do_fetch()

    assert interp.get_telemetry() is None

    client.queue.append(fix(10.0, 20.0))
    interp._do_fetch()
    assert interp.get_telemetry().latitude == pytest.approx(10.0)


def test_velocity_resets_after_long_gap(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    client.queue += [fix(0.0, 0.0), fix(40.0, -142.0)]
    interp._do_fetch()
    clock.mono += 3600  # an hour-long outage
    interp._do_fetch()

    # The raw delta would wrap to a westward velocity; the ISS always
    # moves east, so the estimate must fall back to the nominal rate.
    assert interp._lon_velocity == pytest.approx(main._NOMINAL_LON_VELOCITY)
    assert interp._lat_velocity == 0.0


def test_velocity_estimated_from_close_fixes(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    client.queue += [fix(10.0, 20.0), fix(11.0, 22.0)]
    interp._do_fetch()
    clock.mono += 30
    interp._do_fetch()

    assert interp._lon_velocity == pytest.approx(2.0 / 30)
    assert interp._lat_velocity == pytest.approx(1.0 / 30)


def run_fetch_loop_once(interp):
    """Run one pass of the fetch loop on this thread and return how long it
    asked to wait before the next fetch."""
    waits = []

    def wait(seconds):
        waits.append(seconds)
        interp._running = False  # end the loop after this pass

    interp._stop_evt = SimpleNamespace(wait=wait)
    interp._running = True
    interp._generation = 1
    interp._fetch_loop(1)
    assert len(waits) == 1
    return waits[0]


def test_fetches_at_the_api_interval_while_healthy(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client, api_interval=30.0)
    client.queue.append(fix(0.0, 0.0))
    assert run_fetch_loop_once(interp) == 30.0


def test_backoff_doubles_then_holds_at_the_maximum(clock):
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    waits = []
    for _ in range(4):
        client.queue.append(ISSFetchError("network down"))
        waits.append(run_fetch_loop_once(interp))
    assert waits == [30.0, 60.0, 60.0, 60.0]


def test_backoff_survives_a_very_long_outage(clock):
    # 2 ** failures overflowed float after ~1025 failures (a 17 h outage in
    # Dec 2026) and the exception wedged the loop before every later fetch.
    client = FakeClient()
    interp = ISSOrbitInterpolator(client)
    interp._consecutive_failures = 5000
    client.queue.append(ISSFetchError("network down"))
    assert run_fetch_loop_once(interp) == 60.0

    client.queue.append(fix(1.0, 2.0))
    assert run_fetch_loop_once(interp) == 30.0
    assert interp.get_telemetry().latitude == pytest.approx(1.0)


def test_stale_data_alone_does_not_restart_the_thread(clock):
    interp = ISSOrbitInterpolator(FakeClient())
    interp._thread = SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
    interp._thread_heartbeat = clock.mono
    interp._last_fetch_time = clock.mono - 6 * 3600  # six hours without data
    assert interp.restart_if_needed() is False


def test_dead_or_wedged_thread_is_restarted(clock, monkeypatch):
    interp = ISSOrbitInterpolator(FakeClient())
    started = []
    monkeypatch.setattr(interp, "start", lambda: started.append(True))

    interp._thread = SimpleNamespace(is_alive=lambda: False, join=lambda timeout: None)
    assert interp.restart_if_needed() is True

    interp._thread = SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
    interp._thread_heartbeat = clock.mono - main._THREAD_STALE_SEC - 1
    assert interp.restart_if_needed() is True
    assert started == [True, True]


def test_watchdog_pings_only_while_main_loop_and_renderer_are_fresh(monkeypatch):
    sent = []
    monkeypatch.setattr(main, "sd_notify", sent.append)
    status = {"ages": (0.1, 0.1)}
    pinger = main.WatchdogPinger(lambda: status["ages"])

    def tick_once():
        ticks = iter([False, True])  # one pass, then stop
        pinger._stop_evt = SimpleNamespace(wait=lambda _s: next(ticks))
        pinger.run()

    tick_once()
    assert sent == ["WATCHDOG=1"]

    status["ages"] = (0.1, pinger.STALE_THRESHOLD_SEC + 1)  # renderer stuck
    tick_once()
    status["ages"] = (pinger.STALE_THRESHOLD_SEC + 1, 0.1)  # main loop stuck
    tick_once()
    assert sent == ["WATCHDOG=1"]
