"""Tests for the theme loader and the HUD style cascade."""

import tomllib

from iss_display import theme
from iss_display.theme import (
    HudStyle, TextStyle, Theme, TopBarStyle, HudElement,
    resolve_border_color, resolve_text_style,
)


def test_overrides_merge_over_defaults():
    built = theme._build(Theme, {
        "globe": {"num_frames": 12, "ocean_color": [1, 2, 3]},
        "hud": {"top": {"lat": {"label": {"color": [9, 8, 7]}}}},
    })
    assert built.globe.num_frames == 12
    assert built.globe.ocean_color == (1, 2, 3)        # lists become tuples
    assert built.globe.scale == Theme().globe.scale     # untouched default
    assert built.hud.top.lat.label.color == (9, 8, 7)
    assert built.hud.top.lat.cell_width == 85           # sibling default survives
    assert built.hud.bottom == Theme().hud.bottom


def test_text_style_cascade():
    hud = HudStyle(label=TextStyle(color=(1, 1, 1), size=11))
    bar = TopBarStyle(label=TextStyle(color=(2, 2, 2)))
    element = HudElement(label=TextStyle(size=20))

    resolved = resolve_text_style("label", element, bar, hud)
    assert resolved.color == (2, 2, 2)   # from the bar
    assert resolved.size == 20           # from the element
    assert resolved.font is None         # nobody set one

    # Black and zero are real values, not "unset"
    black = resolve_text_style("label", HudElement(label=TextStyle(color=(0, 0, 0))), bar, hud)
    assert black.color == (0, 0, 0)


def test_border_color_cascade():
    hud = HudStyle(border_color=(5, 5, 5))
    assert resolve_border_color(TopBarStyle(), hud) == (5, 5, 5)
    assert resolve_border_color(TopBarStyle(border_color=(6, 6, 6)), hud) == (6, 6, 6)


def test_committed_theme_loads_as_written():
    path = theme._find_theme_toml()
    assert path is not None
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    assert theme.THEME.globe.num_frames == raw["globe"]["num_frames"]
    assert theme.THEME.globe.ocean_color == tuple(raw["globe"]["ocean_color"])
