"""Tests for the iss-set-location command: parsing, lookup, editing .env."""

import os
import stat

import pytest
import requests

from iss_display import set_location
from iss_display.set_location import (
    LocationError, Place, lookup, main, narrow_by_state, parse_coordinates,
    read_home, write_home)


# ── Coordinates ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("37.77 -122.42", (37.77, -122.42)),
    ("37.77,-122.42", (37.77, -122.42)),
    ("  37.77 ,  -122.42 ", (37.77, -122.42)),
    ("37.77N 122.42W", (37.77, -122.42)),
    ("37.77° N, 122.42° W", (37.77, -122.42)),
    ("122.42W 37.77N", (37.77, -122.42)),
    ("33.87s 151.21e", (-33.87, 151.21)),
    ("-90 180", (-90.0, 180.0)),
    ("+51.5 -0.13", (51.5, -0.13)),
])
def test_reads_coordinates(text, expected):
    assert parse_coordinates(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", [
    "90210", "Portland, OR", "SW1A 1AA", "12 Main Street", "", "37.77", "1 2 3",
])
def test_leaves_place_names_for_the_lookup(text):
    assert parse_coordinates(text) is None


@pytest.mark.parametrize("text, problem", [
    ("122.42 37.77", "Latitude comes first"),
    ("37.77 190", "Longitude must be between"),
    ("-37.77S 122.42W", "not both"),
    ("37.77N 122.42", "both numbers or neither"),
    ("37.77N 40.1S", "N or S and the other E or W"),
])
def test_explains_impossible_coordinates(text, problem):
    with pytest.raises(LocationError, match=problem):
        parse_coordinates(text)


# ── Lookup ───────────────────────────────────────────────────────────────

class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"HTTP {self.status}")

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class FakeSession:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


CHICAGO = {"lat": "41.8755616", "lon": "-87.6244212",
           "display_name": "Chicago, Cook County, Illinois, United States"}


def test_lookup_returns_rounded_places_in_order():
    session = FakeSession(FakeResponse([
        CHICAGO,
        {"lat": "-12.81722", "lon": "34.78583", "display_name": "Chicago, Niassa, Mozambique"},
    ]))
    assert lookup("Chicago", session=session) == [
        Place(41.88, -87.62, "Chicago, Cook County, Illinois, United States"),
        Place(-12.82, 34.79, "Chicago, Niassa, Mozambique"),
    ]


def test_lookup_sends_the_query_and_names_itself():
    session = FakeSession(FakeResponse([CHICAGO]))
    lookup("Chicago, IL", country="US", session=session)
    url, kwargs = session.calls[0]
    assert url.startswith("https://nominatim.openstreetmap.org/")
    assert kwargs["params"]["q"] == "Chicago, IL"
    assert kwargs["params"]["countrycodes"] == "us"
    assert kwargs["headers"]["User-Agent"].startswith("iss-display")
    assert kwargs["timeout"]


def test_lookup_drops_repeats_and_broken_entries():
    session = FakeSession(FakeResponse([
        CHICAGO,
        dict(CHICAGO, lat="41.9"),                    # same name again
        {"lat": "north", "lon": "1", "display_name": "Nowhere"},
        {"display_name": "No position"},
        {"lat": "95", "lon": "0", "display_name": "Off the globe"},
    ]))
    assert [p.name for p in lookup("Chicago", session=session)] == [CHICAGO["display_name"]]


@pytest.mark.parametrize("answer", [
    requests.ConnectionError("no route"),
    requests.Timeout("slow"),
    FakeResponse([], status=429),
    FakeResponse(ValueError("not JSON")),
    FakeResponse({"error": "nope"}),
], ids=["offline", "timeout", "refused", "not-json", "not-a-list"])
def test_lookup_failures_suggest_coordinates(answer):
    with pytest.raises(LocationError, match="latitude and longitude"):
        lookup("Chicago", session=FakeSession(answer))


SPRINGFIELDS = [
    Place(42.1, -72.59, "Springfield, Hampden County, Massachusetts, United States"),
    Place(39.8, -89.64, "Springfield, Sangamon County, Illinois, United States"),
]


@pytest.mark.parametrize("query", ["Springfield, MA", "springfield ma", "Springfield,MA "])
def test_a_state_abbreviation_narrows_the_matches(query):
    assert narrow_by_state(query, SPRINGFIELDS) == SPRINGFIELDS[:1]


@pytest.mark.parametrize("query", ["Springfield", "Springfield, Massachusetts",
                                   "Springfield, OR", "Springfield, ZZ", "MA"])
def test_matches_are_kept_when_no_state_applies(query):
    assert narrow_by_state(query, SPRINGFIELDS) == SPRINGFIELDS


def test_a_country_code_that_is_also_a_state_is_left_alone():
    berlin = [Place(52.52, 13.39, "Berlin, Germany"),
              Place(44.47, -71.18, "Berlin, Coos County, New Hampshire, United States")]
    assert narrow_by_state("Berlin, DE", berlin) == berlin


# ── Editing .env ─────────────────────────────────────────────────────────

def test_adds_the_location_to_the_end(tmp_path):
    env = tmp_path / ".env"
    env.write_text("PREVIEW_ONLY=false\n# a comment\nSPI_SPEED_HZ=66700000\n")
    write_home(env, (41.88, -87.62))
    assert env.read_text() == (
        "PREVIEW_ONLY=false\n# a comment\nSPI_SPEED_HZ=66700000\n"
        "\n# Home location for the NEXT PASS countdown\n"
        "HOME_LAT=41.88\nHOME_LON=-87.62\n")
    assert read_home(env) == ("41.88", "-87.62")


def test_replaces_an_existing_location_in_place(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\nHOME_LAT=1.0\nB=2\nHOME_LON=2.0\nHOME_LAT=9\nC=3\n")
    write_home(env, (-33.87, 151.21))
    assert env.read_text() == "A=1\nHOME_LAT=-33.87\nB=2\nHOME_LON=151.21\nC=3\n"


def test_fills_in_the_commented_examples(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# Your location\n#HOME_LAT=37.77\n#HOME_LON=-122.42\n\nGPIO_TOGGLE=17\n")
    write_home(env, (51.5, -0.13))
    assert env.read_text() == (
        "# Your location\nHOME_LAT=51.5\nHOME_LON=-0.13\n\nGPIO_TOGGLE=17\n")


def test_completes_a_half_set_location(tmp_path):
    env = tmp_path / ".env"
    env.write_text("HOME_LAT=1.0\nA=1\n")
    write_home(env, (10.0, 20.0))
    assert env.read_text() == "HOME_LAT=10.0\nA=1\n\nHOME_LON=20.0\n"


def test_setting_twice_changes_nothing_else(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    write_home(env, (41.88, -87.62))
    once = env.read_text()
    write_home(env, (41.88, -87.62))
    assert env.read_text() == once


def test_clear_restores_the_file(tmp_path):
    env = tmp_path / ".env"
    original = "A=1\n# note\nB=2\n"
    env.write_text(original)
    write_home(env, (41.88, -87.62))
    write_home(env, None)
    assert env.read_text() == original
    assert read_home(env) is None


def test_clear_without_a_location_leaves_the_file_alone(tmp_path):
    env = tmp_path / ".env"
    original = "A=1\n\n# trailing notes\n\n"
    env.write_text(original)
    write_home(env, None)
    assert env.read_text() == original


def test_creates_a_private_file_when_none_exists(tmp_path):
    env = tmp_path / ".env"
    write_home(env, (41.88, -87.62))
    assert read_home(env) == ("41.88", "-87.62")
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_keeps_permissions_line_endings_and_symlinks(tmp_path):
    real = tmp_path / "real.env"
    real.write_bytes(b"A=1\r\nB=2\r\n")
    os.chmod(real, 0o640)
    link = tmp_path / ".env"
    link.symlink_to(real)
    write_home(link, (1.5, 2.5))
    assert link.is_symlink()
    assert real.read_bytes() == (
        b"A=1\r\nB=2\r\n\r\n# Home location for the NEXT PASS countdown\r\n"
        b"HOME_LAT=1.5\r\nHOME_LON=2.5\r\n")
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_written_values_load_as_settings(tmp_path, monkeypatch):
    from iss_display.config import _home_location
    env = tmp_path / ".env"
    write_home(env, (-0.00001, 179.99996))
    lat, lon = read_home(env)
    monkeypatch.setenv("HOME_LAT", lat)
    monkeypatch.setenv("HOME_LON", lon)
    assert _home_location() == (0.0, 180.0)
    assert (lat, lon) == ("0.0", "180.0")


# ── The command ──────────────────────────────────────────────────────────

@pytest.fixture
def env(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n")
    return path


@pytest.fixture
def places(monkeypatch):
    """Stands in for the lookup; records what was asked."""
    asked = []
    found = []

    def fake_lookup(query, *, country=None, session=None):
        asked.append((query, country))
        if found and isinstance(found[0], Exception):
            raise found[0]
        return list(found)

    monkeypatch.setattr(set_location, "lookup", fake_lookup)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    return asked, found


def test_command_takes_coordinates_without_a_lookup(env, places, capsys):
    asked, _ = places
    assert main(["37.77", "-122.42", "--env-file", str(env)]) == 0
    assert read_home(env) == ("37.77", "-122.42")
    assert asked == []
    out = capsys.readouterr().out
    assert "37.77, -122.42" in out and str(env) in out and "restart iss-display" in out


def test_command_looks_up_a_city_and_state(env, places, capsys):
    asked, found = places
    found.append(Place(41.88, -87.62, "Chicago, Illinois, United States"))
    assert main(["Chicago,", "IL", "--country", "us", "--env-file", str(env)]) == 0
    assert asked == [("Chicago, IL", "us")]
    assert read_home(env) == ("41.88", "-87.62")
    assert "Chicago, Illinois" in capsys.readouterr().out


def test_command_picks_the_match_in_the_named_state(env, places):
    _, found = places
    found.extend(SPRINGFIELDS)
    assert main(["Springfield,", "MA", "--env-file", str(env)]) == 0
    assert read_home(env) == ("42.1", "-72.59")


def test_command_looks_up_a_postal_code(env, places):
    asked, found = places
    found.append(Place(34.09, -118.41, "90210, Los Angeles, California, United States"))
    assert main(["90210", "--env-file", str(env)]) == 0
    assert asked == [("90210", None)]
    assert read_home(env) == ("34.09", "-118.41")


def test_command_will_not_guess_between_matches(env, places, capsys):
    _, found = places
    found.extend([Place(39.8, -89.64, "Springfield, Illinois"),
                  Place(42.1, -72.59, "Springfield, Massachusetts")])
    assert main(["Springfield", "--env-file", str(env)]) == 2
    captured = capsys.readouterr()
    assert "1. Springfield, Illinois" in captured.out
    assert "2. Springfield, Massachusetts" in captured.out
    assert "--yes" in captured.err
    assert env.read_text() == "A=1\n"


def test_command_takes_the_first_match_with_yes(env, places):
    _, found = places
    found.extend([Place(39.8, -89.64, "Springfield, Illinois"),
                  Place(42.1, -72.59, "Springfield, Massachusetts")])
    assert main(["Springfield", "--yes", "--env-file", str(env)]) == 0
    assert read_home(env) == ("39.8", "-89.64")


def test_command_asks_which_match_at_a_terminal(env, places, monkeypatch):
    _, found = places
    found.extend([Place(39.8, -89.64, "Springfield, Illinois"),
                  Place(42.1, -72.59, "Springfield, Massachusetts")])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["7", "two", "2"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert main(["Springfield", "--env-file", str(env)]) == 0
    assert read_home(env) == ("42.1", "-72.59")


def test_command_cancels_on_an_empty_answer(env, places, monkeypatch):
    _, found = places
    found.extend([Place(1.0, 2.0, "A"), Place(3.0, 4.0, "B")])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert main(["Springfield", "--env-file", str(env)]) == 1
    assert env.read_text() == "A=1\n"


def test_command_prompts_when_given_nothing(env, places, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "51.5N 0.13W")
    assert main(["--env-file", str(env)]) == 0
    assert read_home(env) == ("51.5", "-0.13")


@pytest.mark.parametrize("found_item, message", [
    (None, "No place found"),
    (LocationError("The place lookup failed (ConnectionError)."), "lookup failed"),
], ids=["no-match", "offline"])
def test_command_reports_a_failed_lookup(env, places, capsys, found_item, message):
    _, found = places
    if found_item is not None:
        found.append(found_item)
    assert main(["Atlantis", "--env-file", str(env)]) == 2
    assert message in capsys.readouterr().err
    assert env.read_text() == "A=1\n"


def test_command_rejects_impossible_coordinates(env, places, capsys):
    assert main(["122.42", "37.77", "--env-file", str(env)]) == 2
    assert "Latitude comes first" in capsys.readouterr().err
    assert env.read_text() == "A=1\n"


def test_command_shows_and_clears(env, places, capsys):
    assert main(["--show", "--env-file", str(env)]) == 0
    assert "No home location" in capsys.readouterr().out
    main(["41.88", "-87.62", "--env-file", str(env)])
    capsys.readouterr()
    assert main(["--show", "--env-file", str(env)]) == 0
    assert "41.88, -87.62" in capsys.readouterr().out
    assert main(["--clear", "--env-file", str(env)]) == 0
    assert env.read_text() == "A=1\n"


def test_command_warns_where_there_are_no_passes(env, places, capsys):
    assert main(["69.65", "18.96", "--env-file", str(env)]) == 0
    assert "UTC clock" in capsys.readouterr().out
    assert main(["40", "-100", "--env-file", str(env)]) == 0
    assert "UTC clock" not in capsys.readouterr().out


def test_default_file_is_the_one_in_the_current_folder(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("A=1\n")
    monkeypatch.chdir(tmp_path)
    assert set_location.default_env_path() == tmp_path / ".env"


def test_default_file_falls_back_to_the_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project = set_location.Path(set_location.__file__).resolve().parents[2]
    assert set_location.default_env_path() == project / ".env"
