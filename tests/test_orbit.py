"""Tests for SGP4 propagation: the positions must match an independent source."""

import pytest

from iss_display.data.orbit import Orbit, OrbitError

from iss_fixtures import EPOCH, LINE1, LINE2, REFERENCE


@pytest.mark.parametrize("when,lat,lon,alt,speed", REFERENCE)
def test_position_matches_an_independent_service(when, lat, lon, alt, speed):
    point = Orbit(LINE1, LINE2).subpoint(when)
    # 0.001° is about 100 m on the ground
    assert point.latitude == pytest.approx(lat, abs=1e-3)
    assert point.longitude == pytest.approx(lon, abs=1e-3)
    assert point.altitude_km == pytest.approx(alt, abs=0.05)
    assert point.velocity_kmh == pytest.approx(speed, abs=1.0)


def test_epoch_is_read_from_the_elements():
    assert Orbit(LINE1, LINE2).epoch == pytest.approx(EPOCH, abs=0.01)


def test_positions_stay_in_range_over_a_day():
    orbit = Orbit(LINE1, LINE2)
    for minute in range(0, 24 * 60, 7):
        point = orbit.subpoint(EPOCH + minute * 60)
        assert -51.9 <= point.latitude <= 51.9      # bounded by the inclination
        assert -180.0 <= point.longitude < 180.0
        assert 380 < point.altitude_km < 460
        assert 27000 < point.velocity_kmh < 28000


def test_surrounding_whitespace_is_tolerated():
    assert Orbit(LINE1 + "\r", "  " + LINE2 + "\n").line1 == LINE1


def checksummed(first_68_columns):
    total = sum(int(c) if c.isdigit() else c == "-" for c in first_68_columns)
    return first_68_columns + str(total % 10)


@pytest.mark.parametrize("line1,line2,message", [
    ("", "", "not a two-line element set"),
    (LINE2, LINE1, "not a two-line element set"),
    (LINE1[:-1] + "0", LINE2, "checksum"),
    (LINE1, LINE2.replace("51.6320", "51.6330"), "checksum"),
    # A well-formed set for another satellite
    (checksummed("1 33591U 09005A   26354.50000000  .00000100  00000+0  75000-4 0  999"),
     checksummed("2 33591  99.0500 100.0000 0013500 200.0000 160.0000 14.1300000090000"),
     "not the ISS"),
], ids=["empty", "swapped", "bad-checksum-1", "edited-line-2", "other-satellite"])
def test_bad_elements_are_rejected(line1, line2, message):
    with pytest.raises(OrbitError, match=message):
        Orbit(line1, line2)


# ─── Passes ───────────────────────────────────────────────────────────────

def spherical_elevation(point, lat, lon):
    """Elevation of the ISS from the ground by a second route: the angle
    between observer and subpoint on a spherical Earth."""
    import math
    earth = 6371.0
    p1, p2 = math.radians(lat), math.radians(point.latitude)
    dlon = math.radians(point.longitude - lon)
    cos_angle = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dlon)
    angle = math.acos(max(-1.0, min(1.0, cos_angle)))
    return math.degrees(math.atan2(math.cos(angle) - earth / (earth + point.altitude_km),
                                   math.sin(angle)))


@pytest.mark.parametrize("lat,lon", [(0.0, 0.0), (40.0, -100.0), (-35.0, 150.0), (51.5, 0.0)])
def test_elevation_agrees_with_spherical_geometry(lat, lon):
    orbit = Orbit(LINE1, LINE2)
    checked = 0
    for minute in range(0, 24 * 60, 3):
        when = EPOCH + minute * 60
        elevation = float(orbit.elevation(lat, lon, when)[0])
        if elevation > -5.0:  # near or above the horizon, where it matters
            assert elevation == pytest.approx(
                spherical_elevation(orbit.subpoint(when), lat, lon), abs=0.6)
            checked += 1
    assert checked >= 5


def test_station_is_straight_up_from_its_own_subpoint():
    orbit = Orbit(LINE1, LINE2)
    when = EPOCH + 5000
    below = orbit.subpoint(when)
    assert orbit.elevation(below.latitude, below.longitude, when)[0] > 89.9


def test_next_pass_brackets_the_time_overhead():
    orbit = Orbit(LINE1, LINE2)
    overhead = EPOCH + 5000
    below = orbit.subpoint(overhead)
    home = (below.latitude, below.longitude)

    rise, set_ = orbit.next_pass(*home, overhead - 20 * 60)
    assert rise < overhead < set_
    assert 5 * 60 < set_ - rise < 8 * 60   # an overhead pass lasts about 6.5 minutes
    # The times are where the station crosses 10 degrees, to the second
    elevation = orbit.elevation(*home, [rise - 2, rise + 2, set_ - 2, set_ + 2])
    assert elevation[0] < 10.0 < elevation[1]
    assert elevation[2] > 10.0 > elevation[3]


def test_next_pass_during_a_pass_starts_now():
    orbit = Orbit(LINE1, LINE2)
    overhead = EPOCH + 5000
    below = orbit.subpoint(overhead)
    rise, set_ = orbit.next_pass(below.latitude, below.longitude, overhead)
    assert rise == overhead
    assert 2.5 * 60 < set_ - overhead < 4 * 60


def test_next_pass_skips_orbits_that_stay_below_the_horizon():
    orbit = Orbit(LINE1, LINE2)
    overhead = EPOCH + 5000
    below = orbit.subpoint(overhead)
    home = (below.latitude, below.longitude)
    _, first_set = orbit.next_pass(*home, overhead)

    rise, set_ = orbit.next_pass(*home, first_set + 1)
    assert rise > first_set + 60 * 60      # not on the very next lap round
    assert rise - first_set < 26 * 3600    # but within about a day
    assert float(orbit.elevation(*home, (rise + set_) / 2)[0]) > 10.0


def test_no_pass_far_from_the_ground_track():
    orbit = Orbit(LINE1, LINE2)
    assert orbit.next_pass(78.0, 15.0, EPOCH) is None     # Svalbard
    assert orbit.next_pass(-80.0, 0.0, EPOCH) is None
