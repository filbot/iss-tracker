"""Tests for ViewToggle switch polarity."""

from types import SimpleNamespace

import pytest

from iss_display.app import main
from iss_display.app.main import ViewToggle


@pytest.fixture
def pin(monkeypatch):
    """Fake GPIO whose input level is set through pin.level."""
    state = SimpleNamespace(level=1)
    fake_gpio = SimpleNamespace(
        IN="in",
        PUD_UP="up",
        setup=lambda *args, **kwargs: None,
        input=lambda _pin: state.level,
    )
    monkeypatch.setattr(main, "GPIO", fake_gpio, raising=False)
    monkeypatch.setattr(main, "_HW_AVAILABLE", True)
    return state


def test_open_or_missing_switch_shows_iss_view(pin):
    # The pull-up holds an unwired pin HIGH, same as an open switch.
    pin.level = 1
    toggle = ViewToggle(17, preview_mode=False)
    assert toggle.poll() == ViewToggle.ISS_VIEW
    assert not toggle.view_changed()


def test_closed_switch_shows_crew_view(pin):
    pin.level = 0
    toggle = ViewToggle(17, preview_mode=False)
    assert toggle.poll() == ViewToggle.CREW_VIEW
    assert toggle.view_changed()


def test_view_follows_switch(pin):
    toggle = ViewToggle(17, preview_mode=False)
    pin.level = 0
    assert toggle.poll() == ViewToggle.CREW_VIEW
    pin.level = 1
    assert toggle.poll() == ViewToggle.ISS_VIEW
    assert toggle.view_changed()
    assert toggle.poll() == ViewToggle.ISS_VIEW
    assert not toggle.view_changed()


def test_invert_swaps_positions(pin):
    toggle = ViewToggle(17, preview_mode=False, invert=True)
    pin.level = 0
    assert toggle.poll() == ViewToggle.ISS_VIEW
    pin.level = 1
    assert toggle.poll() == ViewToggle.CREW_VIEW
    assert toggle.view_changed()


def test_preview_mode_stays_on_iss_view(pin):
    pin.level = 0
    toggle = ViewToggle(17, preview_mode=True)
    assert toggle.poll() == ViewToggle.ISS_VIEW
