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
