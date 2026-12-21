"""Tests for the People in Space view: everything drawn must stay on screen."""

import dataclasses
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from iss_display.config import Settings
from iss_display.data.astros_client import AstrosClient, AstrosData, CrewMember
from iss_display.display.lcd_driver import LcdDisplay

MARGIN = 8

# The feed on 2026-12-21: ten people, four spacecraft, two stations.
LIVE = [
    ("Zhu Yangzhu", "Shenzhou 23", False),
    ("Pyotr Dubrov", "Soyuz MS-29", True),
    ("Anna Kikina", "Soyuz MS-29", True),
    ("Anil Menon", "Soyuz MS-29", True),
    ("Jessica Watkins", "Crew-13 Dragon", True),
    ("Luke Delaney", "Crew-13 Dragon", True),
    ("Joshua Kutryk", "Crew-13 Dragon", True),
    ("Sergey Teteryatnikov", "Crew-13 Dragon", True),
    ("Tang Hongbo", "Shenzhou 24", False),
    ("Wu Yi", "Shenzhou 24", False),
]

# A handover with two visiting vehicles and a free flyer: 19 people, the
# most that have ever been in orbit at once.
BUSY = LIVE + [
    ("Christopher Williams-Fernandez", "Axiom-6 Crew Dragon", True),
    ("Aleksandr Gorbunov", "Axiom-6 Crew Dragon", True),
    ("Sultan Al Neyadi", "Axiom-6 Crew Dragon", True),
    ("Sophie Adenot", "Axiom-6 Crew Dragon", True),
    ("Oleg Kononenko", "Soyuz MS-30", True),
    ("Nikolai Chub", "Soyuz MS-30", True),
    ("Loral O'Hara", "Soyuz MS-30", True),
    ("Jared Isaacman", "Polaris Dragon", False),
    ("Sarah Gillis", "Polaris Dragon", False),
]


def crew_data(rows, age_sec=0, expedition=75):
    crew = [CrewMember(name, craft, on_iss) for name, craft, on_iss in rows]
    return AstrosData(count=len(crew), crew=crew, timestamp=time.time(),
                      expedition=expedition,
                      fetched_mono=time.monotonic() - age_sec)


@pytest.fixture(scope="module")
def lcd(tmp_path_factory):
    settings = dataclasses.replace(
        Settings.load(), preview_only=True,
        preview_dir=tmp_path_factory.mktemp("previews"),
    )
    display = LcdDisplay(settings)
    display._save_preview = lambda *_args, **_kwargs: None
    return display


def render(lcd, data):
    lcd.invalidate_crew_cache()
    assert lcd.render_crew_view(data) is True
    return np.array(lcd._crew_img).max(axis=2) > 0


def assert_inside_margins(lcd, ink):
    cols = np.where(ink.any(axis=0))[0]
    rows = np.where(ink.any(axis=1))[0]
    assert cols.min() >= MARGIN
    assert cols.max() <= lcd.width - MARGIN
    assert rows.max() < lcd.height
    # The strip between the list and the footer rule stays empty, so the
    # list never runs into the footer.
    assert not ink[lcd._crew_list_bottom + 1:lcd.height - 28].any()


@pytest.mark.parametrize("rows", [
    LIVE,
    BUSY,
    [],
    [("Wu Yi", "Shenzhou 24", False)],
    [("A Very Long Name That Could Never Fit On One Line", "An Equally Long Spacecraft Name Mk II", True)],
    [(f"Person Number {i}", f"Free Flyer {i % 12}", False) for i in range(40)],
], ids=["live", "busy", "empty", "one", "long", "forty"])
def test_everything_stays_on_screen(lcd, rows):
    assert_inside_margins(lcd, render(lcd, crew_data(rows)))


def test_stale_footer_stays_on_screen(lcd):
    ink = render(lcd, crew_data(BUSY * 3, age_sec=50 * 3600))
    assert_inside_margins(lcd, ink)


def test_no_data_screen(lcd):
    ink = render(lcd, None)
    assert_inside_margins(lcd, ink)
    assert ink[lcd._CREW_LIST_TOP:lcd._crew_list_bottom].any()  # says NO DATA


def test_live_data_uses_roomy_rows_and_shows_everyone(lcd):
    data = crew_data(LIVE)
    order, groups, row_h, capacity = lcd._crew_layout(data.crew)
    assert order == ["ISS", "TIANGONG"]
    assert [len(groups[g]) for g in order] == [7, 3]
    assert row_h == 22
    assert capacity == len(LIVE)


def test_busy_day_shrinks_rows_instead_of_hiding_people(lcd):
    data = crew_data(BUSY)
    order, _groups, row_h, capacity = lcd._crew_layout(data.crew)
    assert order == ["ISS", "TIANGONG", "POLARIS DRAGON"]
    assert row_h < 22
    assert capacity == len(BUSY)


def test_overflow_is_counted_not_silent(lcd):
    rows = [(f"Person Number {i}", "Soyuz MS-99", True) for i in range(40)]
    data = crew_data(rows)
    _order, _groups, _row_h, capacity = lcd._crew_layout(data.crew)
    assert 0 < capacity < 40
    with_more = render(lcd, data)
    footer = slice(lcd.height - 24, lcd.height)
    right_half = slice(lcd.width // 2, lcd.width)
    assert with_more[footer, right_half].any()          # "+N MORE"
    assert not render(lcd, crew_data(LIVE))[footer, right_half].any()


def test_fit_text_shortens_to_the_width(lcd):
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    font = lcd._crew_list_font
    assert lcd._fit_text(draw, "WU YI", font, 200) == "WU YI"
    fitted = lcd._fit_text(draw, "CHRISTOPHER WILLIAMS-FERNANDEZ", font, 120)
    assert fitted.endswith("…")
    assert lcd._text_w(draw, fitted, font) <= 120


def test_age_label(lcd):
    assert lcd.crew_age_label(None) == ""
    assert lcd.crew_age_label(crew_data(LIVE, age_sec=5)) == "UPDATED JUST NOW"
    assert lcd.crew_age_label(crew_data(LIVE, age_sec=4 * 60 + 5)) == "UPDATED 4M AGO"
    assert lcd.crew_age_label(crew_data(LIVE, age_sec=3 * 3600 + 5)) == "NO LINK - UPDATED 3H AGO"


def test_unchanged_data_is_not_redrawn(lcd):
    data = crew_data(LIVE)
    lcd.invalidate_crew_cache()
    assert lcd.render_crew_view(data) is True
    assert lcd.render_crew_view(data) is False


def test_location():
    assert CrewMember("A", "Crew-13 Dragon", True).location == "ISS"
    assert CrewMember("B", "Shenzhou 24", False).location == "TIANGONG"
    assert CrewMember("C", "Polaris Dragon", False).location == "POLARIS DRAGON"
    # Feeds without the flag fall back to the craft name.
    assert CrewMember("D", "ISS").location == "ISS"


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def test_client_reads_station_flag_and_expedition():
    client = AstrosClient()
    payload = {
        "number": 2,
        "iss_expedition": 75,
        "people": [
            {"name": "Anil Menon", "spacecraft": "Soyuz MS-29", "iss": True},
            {"name": "Wu Yi", "spacecraft": "Shenzhou 24", "iss": False},
        ],
    }
    client._session.get = lambda *_args, **_kwargs: FakeResponse(payload)
    client._do_fetch()
    data = client.get_astros()
    assert data.expedition == 75
    assert [m.location for m in data.crew] == ["ISS", "TIANGONG"]


def test_client_tolerates_missing_extras():
    client = AstrosClient()
    payload = {"people": [{"name": "Wu Yi", "spacecraft": "Shenzhou 24"}]}
    client._session.get = lambda *_args, **_kwargs: FakeResponse(payload)
    client._do_fetch()
    data = client.get_astros()
    assert data.expedition is None
    assert data.crew[0].on_iss is None
    assert data.crew[0].location == "TIANGONG"
