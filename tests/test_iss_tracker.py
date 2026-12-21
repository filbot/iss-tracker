"""Tests for ISSTracker: when it reports a position, how it refreshes its
orbital elements, and what survives a restart."""

import json
from types import SimpleNamespace

import pytest

from iss_display.data import iss_tracker
from iss_display.data.iss_client import FetchedElements, ISSFetchError
from iss_display.data.iss_tracker import ISSTracker
from iss_display.data.orbit import Orbit

from iss_fixtures import EPOCH, LINE1, LINE2, REFERENCE

# A second genuine set, so "the elements changed" can be told apart
NEWER_LINE1 = "1 25544U 98067A   26354.80248596  .00003030  00000+0  61201-4 0  9991"
NEWER_LINE2 = "2 25544  51.6321  96.4588 0006895 150.0174 210.1211 15.49933219600680"

NOW = REFERENCE[0][0]  # a moment with a known true position


class FakeClient:
    """Returns queued element sets (or raises queued errors) from get_elements()."""

    def __init__(self, clock):
        self.clock = clock
        self.queue = []
        self.calls = 0

    def serve(self, line1=LINE1, line2=LINE2, server_clock_offset=0.0):
        self.queue.append((line1, line2, server_clock_offset))

    def fail(self):
        self.queue.append(ISSFetchError("network down"))

    def get_elements(self):
        self.calls += 1
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        line1, line2, offset = item
        return FetchedElements(Orbit(line1, line2), "test.example",
                               None if offset is None else self.clock.true_time + offset)

    def reset_session(self):
        pass


@pytest.fixture
def clock(monkeypatch):
    """Controllable clocks patched into the tracker. wall is what the system
    clock claims; true_time is what servers say. They differ on a Pi that
    has just booted."""
    c = SimpleNamespace(mono=1000.0, wall=float(NOW), true_time=float(NOW), synced=True)

    def advance(seconds):
        c.mono += seconds
        c.wall += seconds
        c.true_time += seconds

    c.advance = advance
    monkeypatch.setattr(iss_tracker, "time", SimpleNamespace(
        monotonic=lambda: c.mono,
        time=lambda: c.wall,
        sleep=advance,
    ))
    return c


def make(clock, cache_path=None):
    client = FakeClient(clock)
    return ISSTracker(client, cache_path, clock_synced=lambda: clock.synced), client


# ─── Position ─────────────────────────────────────────────────────────────

def test_no_position_until_elements_arrive(clock):
    tracker, client = make(clock)
    assert tracker.get_telemetry() is None

    client.fail()
    tracker._do_fetch()
    assert tracker.get_telemetry() is None

    client.serve()
    tracker._do_fetch()
    assert tracker.get_telemetry() is not None


def test_position_is_the_true_one(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    for when, lat, lon, alt, speed in REFERENCE:
        clock.advance(when - clock.wall)
        fix = tracker.get_telemetry()
        assert fix.latitude == pytest.approx(lat, abs=1e-3)
        assert fix.longitude == pytest.approx(lon, abs=1e-3)
        assert fix.altitude_km == pytest.approx(alt, abs=0.05)
        assert fix.velocity_kmh == pytest.approx(speed, abs=1.0)


def test_position_keeps_moving_through_a_long_outage(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    first = tracker.get_telemetry()

    clock.advance(3 * 86400)  # three days with no network
    later = tracker.get_telemetry()
    assert later is not None
    assert later.data_age_sec == pytest.approx(3 * 86400)
    assert (later.latitude, later.longitude) != (first.latitude, first.longitude)


def test_data_age_ignores_wall_clock_steps(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()

    clock.mono += 12.0
    clock.wall += 12.0 + 2.5  # NTP nudges the wall clock forward
    assert tracker.get_telemetry().data_age_sec == pytest.approx(12.0)


# ─── Clock trust ──────────────────────────────────────────────────────────

def test_no_position_from_an_unsynchronised_clock(clock):
    # Just booted: the clock still shows the last shutdown, three hours ago,
    # which would put the marker two orbits away from the truth.
    clock.synced = False
    clock.wall -= 3 * 3600
    tracker, client = make(clock)
    client.serve(server_clock_offset=0.0)
    tracker._do_fetch()
    assert tracker.get_telemetry() is None
    assert tracker._next_delay() == iss_tracker._UNSYNCED_RECHECK_SEC

    # NTP sets the clock; no new download is needed
    clock.wall = clock.true_time
    clock.synced = True
    clock.mono += 2.0
    assert tracker.get_telemetry() is not None


def test_agreeing_with_a_server_is_enough_to_trust_the_clock(clock):
    clock.synced = False  # e.g. a time daemon systemd doesn't report on
    tracker, client = make(clock)
    client.serve(server_clock_offset=-1.0)
    tracker._do_fetch()
    assert tracker.get_telemetry() is not None


def test_clock_stays_trusted_once_it_has_synchronised(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    assert tracker.get_telemetry() is not None
    clock.synced = False
    clock.advance(86400)
    assert tracker.get_telemetry() is not None


def test_wait_for_first_fix(clock):
    tracker, client = make(clock)
    assert tracker.wait_for_first_fix(3.0) is False
    assert clock.mono == pytest.approx(1003.0, abs=0.06)

    client.serve()
    tracker._do_fetch()
    before = clock.mono
    assert tracker.wait_for_first_fix(3.0) is True
    assert clock.mono == before  # no waiting when a position is ready


# ─── Refreshing ───────────────────────────────────────────────────────────

def test_refreshes_every_couple_of_hours_while_healthy(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    assert tracker._next_delay() == iss_tracker._REFRESH_SEC


def test_retries_quickly_until_the_first_elements_arrive(clock):
    tracker, client = make(clock)
    delays = []
    for _ in range(4):
        client.fail()
        tracker._do_fetch()
        delays.append(tracker._next_delay())
    assert delays == [30.0, 60.0, 60.0, 60.0]


def test_backs_off_further_when_it_already_has_elements(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    delays = []
    for _ in range(7):
        client.fail()
        tracker._do_fetch()
        delays.append(tracker._next_delay())
    assert delays == [30.0, 60.0, 120.0, 240.0, 480.0, 900.0, 900.0]


def test_backoff_survives_a_very_long_outage(clock):
    # 2 ** failures overflowed float after ~1025 failures (a 17 h outage in
    # Dec 2026) and the exception wedged the loop before every later fetch.
    tracker, client = make(clock)
    tracker._consecutive_failures = 5000
    client.fail()
    tracker._do_fetch()
    assert tracker._next_delay() == iss_tracker._BACKOFF_MAX_NO_ELEMENTS

    client.serve()
    tracker._do_fetch()
    assert tracker._next_delay() == iss_tracker._REFRESH_SEC
    assert tracker.get_telemetry() is not None


def test_failed_refresh_keeps_the_elements_in_hand(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    clock.advance(7200)
    client.fail()
    tracker._do_fetch()
    fix = tracker.get_telemetry()
    assert fix is not None
    assert fix.data_age_sec == pytest.approx(7200)


def test_elements_from_a_stuck_source_are_refused(clock):
    clock.advance(30 * 86400)  # the fixture set is now a month old
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    assert tracker.get_telemetry() is None
    assert tracker._consecutive_failures == 1


def test_fetch_loop_downloads_then_waits_the_given_delay(clock):
    tracker, client = make(clock)
    client.serve()
    waits = []

    def wait(seconds):
        waits.append(seconds)
        clock.advance(seconds)
        if sum(waits) >= iss_tracker._REFRESH_SEC:
            tracker._running = False  # stop once the first interval is over

    tracker._stop_evt = SimpleNamespace(wait=wait)
    tracker._running = True
    tracker._generation = 1
    tracker._fetch_loop(1)

    assert client.calls == 1                       # at once, then not again yet
    assert sum(waits) == iss_tracker._REFRESH_SEC
    assert max(waits) <= iss_tracker._HEARTBEAT_SEC  # heartbeat keeps beating
    assert tracker._thread_heartbeat == pytest.approx(clock.mono, abs=iss_tracker._HEARTBEAT_SEC)


# ─── Supervision ──────────────────────────────────────────────────────────

def test_stale_elements_alone_do_not_restart_the_thread(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    tracker._thread = SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
    clock.advance(5 * 86400)
    tracker._thread_heartbeat = clock.mono
    assert tracker.restart_if_needed() is False


def test_dead_or_wedged_thread_is_restarted(clock, monkeypatch):
    tracker, _ = make(clock)
    started = []
    monkeypatch.setattr(tracker, "start", lambda: started.append(True))

    tracker._thread = SimpleNamespace(is_alive=lambda: False, join=lambda timeout: None)
    assert tracker.restart_if_needed() is True

    tracker._thread = SimpleNamespace(is_alive=lambda: True, join=lambda timeout: None)
    tracker._thread_heartbeat = clock.mono - iss_tracker._THREAD_STALE_SEC - 1
    assert tracker.restart_if_needed() is True
    assert started == [True, True]


# ─── Disk cache ───────────────────────────────────────────────────────────

def test_elements_survive_a_restart_without_network(clock, tmp_path):
    cache = tmp_path / "iss_elements.json"
    tracker, client = make(clock, cache)
    client.serve()
    tracker._do_fetch()
    assert json.loads(cache.read_text())["line1"] == LINE1

    clock.advance(40 * 60)
    restarted, client2 = make(clock, cache)
    fix = restarted.get_telemetry()
    assert fix is not None
    assert fix.data_age_sec == pytest.approx(40 * 60)
    assert client2.calls == 0


def test_restart_does_not_download_again_before_the_refresh_is_due(clock, tmp_path):
    cache = tmp_path / "iss_elements.json"
    tracker, client = make(clock, cache)
    client.serve()
    tracker._do_fetch()

    clock.advance(40 * 60)
    restarted, _ = make(clock, cache)
    assert restarted._initial_delay() == pytest.approx(iss_tracker._REFRESH_SEC - 40 * 60)

    clock.advance(3 * 3600)
    overdue, _ = make(clock, cache)
    assert overdue._initial_delay() == 0.0

    fresh, _ = make(clock)  # no cache at all
    assert fresh._initial_delay() == 0.0


def test_cached_elements_wait_for_the_clock_after_a_reboot(clock, tmp_path):
    cache = tmp_path / "iss_elements.json"
    tracker, client = make(clock, cache)
    client.serve()
    tracker._do_fetch()

    # Power off for five hours; the Pi boots believing no time has passed
    clock.true_time += 5 * 3600
    clock.mono = 10.0
    clock.synced = False
    rebooted, _ = make(clock, cache)
    assert rebooted.get_telemetry() is None
    assert rebooted._initial_delay() == 0.0  # try the network straight away

    clock.wall = clock.true_time
    clock.synced = True
    clock.mono += 2.0
    fix = rebooted.get_telemetry()
    assert fix is not None
    assert fix.data_age_sec == pytest.approx(5 * 3600)


def test_cache_is_not_written_with_an_untrusted_timestamp(clock, tmp_path):
    cache = tmp_path / "iss_elements.json"
    clock.synced = False
    clock.wall -= 3 * 3600
    tracker, client = make(clock, cache)
    client.serve()
    tracker._do_fetch()
    assert not cache.exists()

    clock.wall = clock.true_time
    clock.synced = True
    clock.advance(20.0)
    tracker.get_telemetry()   # notices the clock is now right
    tracker._save_cache()     # what the fetch loop does on its next beat
    assert json.loads(cache.read_text())["fetched_at"] == pytest.approx(clock.wall - 20.0)


def test_new_elements_replace_the_cached_ones(clock, tmp_path):
    cache = tmp_path / "iss_elements.json"
    tracker, client = make(clock, cache)
    client.serve()
    tracker._do_fetch()
    client.serve(NEWER_LINE1, NEWER_LINE2)
    tracker._do_fetch()
    assert json.loads(cache.read_text())["line1"] == NEWER_LINE1


@pytest.mark.parametrize("contents", [
    "", "not json", "{}", '{"line1": "1 x", "line2": "2 y", "fetched_at": 0}',
    json.dumps({"line1": LINE1, "line2": LINE2, "fetched_at": "yesterday"}),
], ids=["empty", "garbage", "no-fields", "bad-elements", "bad-time"])
def test_unreadable_cache_is_ignored(clock, tmp_path, contents):
    cache = tmp_path / "iss_elements.json"
    cache.write_text(contents)
    tracker, client = make(clock, cache)
    assert tracker.get_telemetry() is None
    client.serve()
    tracker._do_fetch()
    assert tracker.get_telemetry() is not None
    assert json.loads(cache.read_text())["line1"] == LINE1


# ─── Next pass ────────────────────────────────────────────────────────────

def home_under_the_track(seconds_ahead):
    """A home location the ISS passes straight over, this long after NOW."""
    below = Orbit(LINE1, LINE2).subpoint(NOW + seconds_ahead)
    return below.latitude, below.longitude


def test_no_next_pass_without_a_home_location(clock):
    tracker, client = make(clock)
    client.serve()
    tracker._do_fetch()
    assert tracker.get_telemetry().next_pass is None


def test_next_pass_is_reported_for_the_home_location(clock):
    client = FakeClient(clock)
    tracker = ISSTracker(client, clock_synced=lambda: True, home=home_under_the_track(1800))
    client.serve()
    tracker._do_fetch()

    rise, set_ = tracker.get_telemetry().next_pass
    assert rise < NOW + 1800 < set_
    assert rise > NOW

    clock.advance(1800)                      # now overhead: same pass, under way
    assert tracker.get_telemetry().next_pass == (rise, set_)

    clock.advance(600)                       # it has set: on to the following one
    later_rise, _ = tracker.get_telemetry().next_pass
    assert later_rise > set_


def test_pass_search_runs_only_when_needed(clock, monkeypatch):
    searches = []
    real = Orbit.next_pass

    def counting(self, lat, lon, start, **kwargs):
        searches.append(start)
        return real(self, lat, lon, start, **kwargs)

    monkeypatch.setattr(Orbit, "next_pass", counting)
    client = FakeClient(clock)
    tracker = ISSTracker(client, clock_synced=lambda: True, home=home_under_the_track(1800))
    client.serve()
    tracker._do_fetch()

    for _ in range(50):                      # the main loop asks ten times a second
        tracker.get_telemetry()
        clock.advance(0.1)
    assert len(searches) == 1

    client.serve(NEWER_LINE1, NEWER_LINE2)   # new elements: search again, once
    tracker._do_fetch()
    tracker.get_telemetry()
    tracker.get_telemetry()
    assert len(searches) == 2


def test_pass_search_retries_hourly_where_the_iss_never_rises(clock, monkeypatch):
    searches = []
    real = Orbit.next_pass
    monkeypatch.setattr(Orbit, "next_pass",
                        lambda self, *a, **k: searches.append(1) or real(self, *a, **k))
    client = FakeClient(clock)
    tracker = ISSTracker(client, clock_synced=lambda: True, home=(78.0, 15.0))
    client.serve()
    tracker._do_fetch()

    assert tracker.get_telemetry().next_pass is None
    clock.advance(1800)
    assert tracker.get_telemetry().next_pass is None
    assert len(searches) == 1
    clock.advance(1801)
    tracker.get_telemetry()
    assert len(searches) == 2
