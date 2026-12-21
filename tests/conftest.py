import dataclasses

import pytest

from iss_display.config import Settings
from iss_display.display.lcd_driver import LcdDisplay


@pytest.fixture(scope="session")
def lcd(tmp_path_factory):
    """One preview-mode display for the whole run (loading the globe frames
    takes about a second). Tests reset whatever state they depend on."""
    settings = dataclasses.replace(
        Settings.load(), preview_only=True,
        preview_dir=tmp_path_factory.mktemp("previews"),
    )
    display = LcdDisplay(settings)
    display._save_preview = lambda *_args, **_kwargs: None
    return display
