import pytest

from iss_display.config import Settings


def load(monkeypatch, **env):
    for name in ("HOME_LAT", "HOME_LON"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings.load()


def test_home_is_optional(monkeypatch):
    assert load(monkeypatch).home is None
    assert load(monkeypatch, HOME_LAT="", HOME_LON=" ").home is None


def test_home_is_read_as_latitude_longitude(monkeypatch):
    assert load(monkeypatch, HOME_LAT="37.77", HOME_LON=" -122.42 ").home == (37.77, -122.42)


@pytest.mark.parametrize("lat,lon,message", [
    ("37.77", "", "both HOME_LAT and HOME_LON"),
    ("", "-122.42", "both HOME_LAT and HOME_LON"),
    ("37.77N", "122.42W", "decimal degrees"),
    ("91", "0", "between -90 and 90"),
    ("0", "-181", "between -180 and 180"),
])
def test_bad_home_is_explained(monkeypatch, lat, lon, message):
    with pytest.raises(ValueError, match=message):
        load(monkeypatch, HOME_LAT=lat, HOME_LON=lon)
