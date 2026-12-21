"""Tests for the ISS view: frame composition, partial updates and the HUD."""

from types import SimpleNamespace

import numpy as np
import pytest

from iss_display.data.geography import region_names
from iss_display.data.iss_client import ISSFix
from iss_display.display import lcd_driver
from iss_display.display.lcd_driver import (
    _ATLAS_CHARSET, _FRAME_RESYNC_THRESHOLD, _format_age, _format_countdown,
    _rgb_to_rgb565,
)
from iss_display.theme import THEME


# 2026-12-21 17:28:41 UTC, the moment the HUD tests draw the clock for
NOW = 1797874121.0


def fix(lat, lon, age=5.0, alt=420.0, vel=27600.0, next_pass=None):
    return ISSFix(latitude=lat, longitude=lon, altitude_km=alt,
                  velocity_kmh=vel, data_age_sec=age, next_pass=next_pass)


@pytest.fixture
def view(lcd, monkeypatch):
    """The shared display, reset to a first frame, with a clock that tests
    step one globe frame at a time."""
    clock = SimpleNamespace(now=5000.0)
    monkeypatch.setattr(lcd_driver, "time", SimpleNamespace(
        monotonic=lambda: clock.now, time=lambda: NOW))
    lcd._rotation_start_time = clock.now
    lcd.force_full_frame()
    top, bottom, key = lcd.render_hud_bytes(fix(10.0, 20.0))
    lcd._hud_cache_key = None
    lcd.apply_hud_bytes(top, bottom, key)
    frame_sec = lcd._rotation_period / lcd.num_frames

    def at_frame(index):
        clock.now = lcd._rotation_start_time + (index + 0.5) * frame_sec

    return SimpleNamespace(lcd=lcd, at_frame=at_frame)


def central_lon(lcd, frame):
    return frame * 360.0 / lcd.num_frames - 180.0


def pixels(lcd):
    return np.frombuffer(bytes(lcd._frame_buf), dtype='>u2').reshape(lcd.height, lcd.width)


def test_first_frame_has_globe_marker_and_hud(view):
    lcd = view.lcd
    view.at_frame(0)
    lcd.update_with_telemetry(fix(0.0, central_lon(lcd, 0)))

    px = pixels(lcd)
    # Facing the viewer, the marker sits dead centre with its highlight on top
    centre = px[lcd.globe_center_y, lcd.globe_center_x]
    assert centre == _rgb_to_rgb565(*THEME.marker.center_color)
    # HUD bars carry text, and the corners outside the disc are background
    assert (px[:lcd._hud_top_height] != lcd._hud_bg565).any()
    assert (px[-lcd._hud_bot_height:] != lcd._hud_bg565).any()
    assert px[lcd._hud_top_height + 2, 2] == lcd._globe_bg565


def test_marker_is_hidden_on_the_far_side(view):
    lcd = view.lcd
    view.at_frame(0)
    lcd.update_with_telemetry(fix(0.0, central_lon(lcd, 0) + 180.0))

    assert lcd._prev_marker_bbox is None
    x0, y0, x1, y1 = lcd._globe_disc_bbox
    assert np.array_equal(pixels(lcd)[y0:y1 + 1, x0:x1 + 1], lcd.globe_frames[0])


def test_no_fix_draws_the_bare_globe(view):
    lcd = view.lcd
    view.at_frame(3)
    lcd.update_with_telemetry(None)

    assert lcd._prev_marker_bbox is None
    x0, y0, x1, y1 = lcd._globe_disc_bbox
    assert np.array_equal(pixels(lcd)[y0:y1 + 1, x0:x1 + 1], lcd.globe_frames[3])


def test_partial_updates_match_a_full_redraw(view):
    """After any run of region updates the buffer must equal what a full
    redraw of the same frame produces, or stale pixels build up on the
    panel (a marker ghost outside the disc, an old HUD bar)."""
    lcd = view.lcd
    last = 40
    for frame in range(last + 1):
        view.at_frame(frame)
        # Sweep the marker across the disc and out past the limb, where it
        # is drawn outside the globe's bounding box, then drop the fix.
        telemetry = fix(20.0, central_lon(lcd, frame) + frame * 4.0) if frame < 35 else None
        if frame == 20:
            lcd.apply_hud_bytes(*lcd.render_hud_bytes(fix(-33.0, 151.0, age=30 * 3600.0)))
        lcd.update_with_telemetry(telemetry)
    partial = bytes(lcd._frame_buf)

    lcd.force_full_frame()
    lcd.update_with_telemetry(None)
    assert lcd._prev_frame_idx == last
    assert bytes(lcd._frame_buf) == partial


def test_hud_bars_go_out_one_per_frame(view):
    lcd = view.lcd
    view.at_frame(0)
    lcd.update_with_telemetry(None)  # full frame sends both bars
    lcd.apply_hud_bytes(*lcd.render_hud_bytes(fix(1.0, 2.0)))
    assert lcd._last_sent_top_version != lcd._hud_top_version

    view.at_frame(1)
    lcd.update_with_telemetry(None)
    assert lcd._last_sent_top_version == lcd._hud_top_version
    assert lcd._last_sent_bottom_version != lcd._hud_bottom_version

    view.at_frame(2)
    lcd.update_with_telemetry(None)
    assert lcd._last_sent_bottom_version == lcd._hud_bottom_version


def test_unchanged_hud_is_not_resent(view):
    lcd = view.lcd
    hud = lcd.render_hud_bytes(fix(1.0, 2.0))
    lcd.apply_hud_bytes(*hud)
    version = lcd._hud_top_version
    lcd.apply_hud_bytes(*hud)
    assert lcd._hud_top_version == version


def test_short_stall_advances_one_frame_long_stall_resyncs(view):
    lcd = view.lcd
    view.at_frame(10)
    lcd.update_with_telemetry(None)
    assert lcd._prev_frame_idx == 10

    view.at_frame(10 + _FRAME_RESYNC_THRESHOLD)  # a little behind: no skip
    lcd.update_with_telemetry(None)
    assert lcd._prev_frame_idx == 11

    view.at_frame(200)  # far behind: snap to the clock
    lcd.update_with_telemetry(None)
    assert lcd._prev_frame_idx == 200


def hud_key(lcd, telemetry):
    return lcd.render_hud_bytes(telemetry, now=NOW)[2]


@pytest.fixture
def home_set(lcd, monkeypatch):
    monkeypatch.setattr(lcd, "_home_set", True)


@pytest.fixture
def no_home(lcd, monkeypatch):
    monkeypatch.setattr(lcd, "_home_set", False)


def test_hud_values(lcd):
    assert hud_key(lcd, fix(-22.56, -43.13)) == "22.56°S|043.13°W|420|27,600|UTC 17:28:41|0"
    assert hud_key(lcd, fix(51.6, 179.99, alt=413.6, vel=27608.4)).startswith(
        "51.60°N|179.99°E|414|27,608|")


def test_hud_flags_elements_not_refreshed_for_a_day(lcd):
    assert hud_key(lcd, fix(0.0, 0.0, age=23 * 3600.0)).endswith("|0")
    assert hud_key(lcd, fix(0.0, 0.0, age=25 * 3600.0)).endswith("|1")


def test_corner_cell_counts_down_to_the_next_pass(lcd, home_set):
    def corner(rise_in, lasts=300.0):
        telemetry = fix(0.0, 0.0, next_pass=(NOW + rise_in, NOW + rise_in + lasts))
        return hud_key(lcd, telemetry).split("|")[4]

    assert corner(5 * 3600 + 7 * 60) == "NEXT PASS 5h07m"
    assert corner(754.0) == "NEXT PASS 12m34s"
    assert corner(0.4) == "NEXT PASS 1s"
    assert corner(0.0) == "NEXT PASS IN VIEW"
    assert corner(-120.0) == "NEXT PASS IN VIEW"   # two minutes into the pass


def test_corner_value_is_amber_and_the_flight_readings_are_not(lcd, home_set):
    amber = _rgb_to_rgb565(247, 220, 84)
    telemetry = fix(0.0, 0.0, next_pass=(NOW + 3600.0, NOW + 3900.0))
    _, bottom, _ = lcd.render_hud_bytes(telemetry, now=NOW)
    bar = np.frombuffer(bottom, dtype='>u2').reshape(lcd._hud_bot_height, lcd.width)
    columns = np.nonzero((bar == amber).any(axis=0))[0]
    assert columns.size > 0
    grid = lcd._hud_grid
    corner_x = grid + lcd._resolved["alt"].cell_width + grid + lcd._resolved["vel"].cell_width
    assert columns.min() >= corner_x


def test_corner_cell_is_a_utc_clock_without_a_pass(lcd, home_set):
    # A home too far north or south for the ISS ever to rise
    assert hud_key(lcd, fix(0.0, 0.0)).split("|")[4] == "UTC 17:28:41"


def test_hud_shows_dashes_without_a_position(lcd, home_set):
    assert hud_key(lcd, None) == "--|--|--|--|NEXT PASS --|1"


def test_hud_shows_dashes_without_a_position_or_home(lcd, no_home):
    # No position can mean the clock isn't set yet, so no clock either
    assert hud_key(lcd, None) == "--|--|--|--|UTC --|1"


def test_format_countdown():
    cases = {
        3 * 86400 + 4 * 3600: "3d04h", 86400: "1d00h", 86399: "23h59m",
        3600: "1h00m", 3599: "59m59s", 60: "1m00s", 59.2: "1m00s", 59: "59s",
        0.01: "1s", 0: "IN VIEW", -30: "IN VIEW",
    }
    assert {s: _format_countdown(s) for s in cases} == cases


def test_corner_cell_never_reaches_the_vel_readout(lcd):
    grid = lcd._hud_grid
    elements = lcd._resolved
    vel_x = grid + elements["alt"].cell_width + grid
    vel_end = (vel_x + lcd._text_width("27,999", elements["vel"].value.atlas)
               + lcd._hud_unit_gap + lcd._text_width("km/h", elements["vel"].unit.atlas))
    available = lcd.width - grid - vel_end
    corner = elements["next_pass"]
    for label in ("NEXT PASS", "UTC"):
        assert set(label) <= set(_ATLAS_CHARSET)
        assert lcd._text_width(label, corner.label.atlas) <= available
    for value in ("23:59:59", "IN VIEW", "23h59m", "59m59s", "99d23h", "--"):
        assert set(value) <= set(_ATLAS_CHARSET), value
        assert lcd._text_width(value, corner.value.atlas) <= available, value


def test_hud_bars_are_the_right_size(lcd):
    top, bottom, _ = lcd.render_hud_bytes(fix(10.0, 20.0))
    assert len(top) == lcd.width * lcd._hud_top_height * 2
    assert len(bottom) == lcd.width * lcd._hud_bot_height * 2


def test_stale_fix_shows_no_link_instead_of_a_region(lcd):
    fresh = lcd.render_hud_bytes(fix(10.0, 20.0, age=5.0))[0]
    stale = lcd.render_hud_bytes(fix(10.0, 20.0, age=5.0 + 30 * 3600.0))[0]
    assert fresh != stale


def test_every_region_name_fits_the_over_cell(lcd):
    grid = lcd._hud_grid
    elements = lcd._resolved
    left_cells = grid + elements["lat"].cell_width + grid + elements["lon"].cell_width
    available = lcd.width - grid - left_cells
    atlas = elements["over"].value.atlas
    tight_gap = max(1, lcd._text_width(" ", atlas) // 3)
    for name in region_names() + ["NO LINK"]:
        assert set(name) <= set(_ATLAS_CHARSET), name
        words = name.split(" ")
        width = sum(lcd._text_width(w, atlas) for w in words) + tight_gap * (len(words) - 1)
        assert width <= available, name


def test_format_age():
    assert [_format_age(s) for s in (0, 59, 60, 3599, 3600, 47 * 3600)] == \
        ["0s", "59s", "1m", "59m", "1h", "47h"]
