"""Names the continent, ocean or sea under a coordinate.

The lookup is a grid shipped with the package: one region per half-degree
cell, built by tools/build_regions.py from the same Natural Earth land
data as the globe.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import numpy as np

REGIONS_PATH = Path(__file__).resolve().parent.parent / "assets" / "regions.npz"

# Size of one grid cell in degrees
CELL_DEG = 0.5

_grid: Optional[np.ndarray] = None
_names: List[str] = []


def _load() -> None:
    global _grid, _names
    try:
        with np.load(REGIONS_PATH) as data:
            grid = data['grid']
            names = [str(n) for n in data['names']]
    except FileNotFoundError:
        raise RuntimeError(
            f"Region grid not found at {REGIONS_PATH}. "
            "Run `python tools/build_regions.py` and commit the result."
        ) from None
    expected = (round(180 / CELL_DEG), round(360 / CELL_DEG))
    if grid.shape != expected or int(grid.max()) >= len(names):
        raise RuntimeError(
            f"{REGIONS_PATH.name} holds a {grid.shape} grid with "
            f"{len(names)} names, expected {expected}. "
            "Run `python tools/build_regions.py` and commit the result."
        )
    _grid, _names = grid, names


def region_names() -> List[str]:
    """Every name get_common_area_name can return."""
    if _grid is None:
        _load()
    return list(_names)


def get_common_area_name(lat: float, lon: float) -> str:
    """Return the continent, ocean or sea at the given coordinates."""
    if _grid is None:
        _load()
    rows, cols = _grid.shape
    row = min(max(int((90.0 - lat) / CELL_DEG), 0), rows - 1)
    col = int((lon + 180.0) / CELL_DEG) % cols
    return _names[_grid[row, col]]
