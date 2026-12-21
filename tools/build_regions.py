#!/usr/bin/env python3
"""Build the region grid behind the HUD's OVER label and save it into the package.

Every half-degree cell of the globe gets the name of the continent, ocean
or sea at its centre. Land comes from the same Natural Earth data as the
globe, so the label agrees with the coastline on screen. Continents and
oceans are told apart by the coarse outlines below.

Run this after editing the outlines or changing map_resolution in
theme.toml, then commit src/iss_display/assets/regions.npz:

    pip install -e '.[render]'
    python tools/build_regions.py
"""

from __future__ import annotations

import sys

import numpy as np

from iss_display.data.geography import CELL_DEG, REGIONS_PATH
from iss_display.theme import THEME

# Outlines are (lon, lat) vertices. They only need to separate one land mass
# or one body of water from its neighbours, so they cut freely across
# anything of the other kind.

AFRICA = [
    (-25, -40), (60, -40), (60, 12), (51.5, 12.6), (45, 12.2), (43.3, 12.5),
    (41, 16), (38.8, 20), (36.5, 24), (34.7, 27), (32.6, 30), (32.6, 31.5),
    (25, 33.5), (20, 34.5), (12, 35), (11.5, 37.6), (3, 37.5), (-6, 35.9),
    (-25, 36),
]

# South edge follows Africa's north edge; east edge runs through the Aegean,
# the Bosphorus, the Caucasus crest, the Caspian and the Urals; west edge
# passes between Iceland and Greenland.
EUROPE = [
    (-30, 36), (-25, 36), (-6, 35.9), (3, 37.5), (11.5, 37.6), (12, 35),
    (20, 34.5), (25, 33.5), (27, 35.5), (26, 39.5), (26.2, 40.3), (29, 40.7),
    (29.1, 41.2), (35, 42.8), (39.5, 43.5), (44, 42.6), (47, 41.5),
    (49.5, 40.7), (50.5, 44.5), (51.9, 47), (55, 51.8), (59, 52), (60, 60),
    (66, 68), (69, 77), (69, 84), (-10, 84), (-10, 73), (-20, 69.5),
    (-28, 66), (-30, 60),
]

# Includes Greenland, Central America and the Caribbean islands; the south
# edge crosses at the Panama-Colombia border.
N_AMERICA = [
    (-180, 15), (-180, 50), (-169, 50), (-169, 84), (-10, 84), (-10, 73),
    (-20, 69.5), (-28, 66), (-30, 60), (-50, 45), (-50, 12.9), (-72, 12.9),
    (-76, 11.5), (-77.3, 9.2), (-77.3, 7.2), (-79, 5), (-95, 5), (-120, 15),
]

# Bounded by the east coast of Africa, the south coast of Asia, the Sunda
# arc and the east coast of Australia.
INDIAN = [
    (20, -60), (20, -34.8), (25, -30), (30, -10), (38, 5), (36, 15), (31, 25),
    (31.8, 29.5), (33, 30.6), (35.3, 30.6), (45, 38), (60, 35), (80, 30),
    (95, 28), (99, 18), (99, 10), (101.5, 5), (103.5, 1.3), (101, -1),
    (104, -5), (105.8, -6.3), (107, -7.2), (112, -7.8), (114.5, -8.3),
    (116, -8.6), (120, -9), (124.5, -9.3), (127, -8.3), (131, -8),
    (135, -8.5), (142.2, -10.6), (142, -15), (145, -25), (146.5, -38),
    (147, -43.6), (147, -60),
]

MEDITERRANEAN = [
    (-5.6, 35), (0, 35), (9, 33), (10, 29.8), (32.4, 29.8), (32.4, 30.8),
    (34.2, 31), (35.8, 33), (36.6, 36.6), (36.6, 37.2), (30, 37.6),
    (28.5, 39.5), (30.2, 40.2), (30.2, 41.05), (22.5, 41.05), (20.5, 41.5),
    (19.8, 42.5), (17.5, 43.8), (15.5, 45.2), (14, 46.2), (11, 46),
    (7, 44.6), (5, 44.3), (2.5, 43.9), (1.5, 42.8), (-1.5, 40), (-2.5, 38),
    (-5.6, 36.8),
]

# North edge runs along the Greater Antilles, east edge down the Lesser
# Antilles, south and west edges through South and Central America.
CARIBBEAN = [
    (-85, 21.9), (-84, 22.3), (-80, 22.3), (-77, 20.6), (-74.2, 20.1),
    (-72.5, 19.2), (-68.5, 18.6), (-66.5, 18.25), (-64.6, 18.4), (-63, 18.1),
    (-61.8, 17.1), (-61.3, 15.4), (-61, 14.5), (-61.2, 13.2), (-61.7, 12.1),
    (-61.5, 10.7), (-62, 10), (-62, 8), (-77, 7), (-77.5, 8.2), (-79.5, 9.1),
    (-81, 8.6), (-83, 9.2), (-84.5, 10.6), (-85, 12), (-87, 14), (-89.2, 15),
    (-89.2, 18), (-88.5, 20.5), (-87.2, 21.6),
]

# Where the Americas split the Pacific from the Atlantic: (lat, lon) points
# down the middle of the land, north to south. Water west of the line is
# Pacific. Caribbean cells are claimed first, which is what lets the line
# jump east across Panama, where the isthmus runs east-west.
AMERICAS_DIVIDE = [
    (66, -100), (20, -100), (17, -95.5), (15.5, -92), (13.2, -86.5),
    (11.5, -85), (10, -83.8), (9.6, -83.8), (9.5, -77), (7, -77), (5, -76),
    (0, -78), (-5, -78), (-15, -72), (-20, -68), (-30, -69), (-40, -70),
    (-50, -72), (-52.5, -70.5), (-56, -67.3), (-60, -67.3),
]

NAMES = [
    "Pacific", "Atlantic", "Indian", "Arctic", "Southern",
    "Med. Sea", "Caribbean", "Black Sea", "Caspian",
    "N. America", "S. America", "Europe", "Africa", "Asia", "Australia",
    "Antarctica",
]
ID = {name: i for i, name in enumerate(NAMES)}


def build() -> np.ndarray:
    import cartopy.io.shapereader as shpreader
    import shapely
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    rows, cols = round(180 / CELL_DEG), round(360 / CELL_DEG)
    lats = 90 - (np.arange(rows) + 0.5) * CELL_DEG
    lons = -180 + (np.arange(cols) + 0.5) * CELL_DEG
    lon, lat = np.meshgrid(lons, lats)

    def inside(outline) -> np.ndarray:
        return shapely.contains_xy(Polygon(outline), lon, lat)

    land_shp = shpreader.natural_earth(
        resolution=THEME.globe.map_resolution, category='physical', name='land')
    land = shapely.contains_xy(
        unary_union(list(shpreader.Reader(land_shp).geometries())), lon, lat)

    grid = np.full((rows, cols), 255, dtype=np.uint8)

    def claim(mask: np.ndarray, name: str) -> None:
        """Give still-unnamed cells in mask to a region. Earlier claims win."""
        grid[mask & (grid == 255)] = ID[name]

    # ── Land ──
    claim(land & (lat < -60), "Antarctica")
    claim(land & inside(AFRICA), "Africa")
    claim(land & inside(EUROPE), "Europe")
    claim(land & (lon <= -169) & (lat >= 60), "Asia")  # Chukotka, east of 180°
    claim(land & inside(N_AMERICA), "N. America")
    claim(land & (lon >= -93) & (lon <= -30) & (lat >= -60) & (lat <= 13), "S. America")
    # Australia stands for Oceania: New Zealand, New Guinea and the islands
    # east of it count; Timor and the rest of Indonesia stay with Asia.
    claim(land & (lon >= 110) & (lat >= -50) & (lat <= -10.8), "Australia")
    claim(land & (lon >= 130.9) & (lat > -10.8) & (lat <= 0), "Australia")
    claim(land & (lon >= 25) & (lat >= -11) & (lat <= 84), "Asia")
    # Land still unnamed is a remote island; it takes the name of its ocean.

    # ── Water ──
    claim(lat > 66, "Arctic")
    claim(lat < -60, "Southern")
    claim((lat >= 36.4) & (lat <= 47.3) & (lon >= 46.5) & (lon <= 55), "Caspian")
    med = inside(MEDITERRANEAN)
    claim((lat >= 40.9) & (lat <= 47.4) & (lon >= 27.3) & (lon <= 42) & ~med, "Black Sea")
    claim(med, "Med. Sea")
    claim(inside(CARIBBEAN), "Caribbean")
    claim(inside(INDIAN), "Indian")
    d_lat, d_lon = (np.array(v, dtype=float) for v in zip(*AMERICAS_DIVIDE))
    divide = np.interp(lat, d_lat[::-1], d_lon[::-1])  # np.interp wants ascending x
    claim((lon >= divide) & (lon <= 20), "Atlantic")
    claim((lon > 20) & (lon <= 45) & (lat >= 29), "Atlantic")  # Baltic, White Sea
    claim(np.ones_like(land), "Pacific")
    return grid


def save_preview(grid: np.ndarray, path: str) -> None:
    """Write a colour-coded PNG of the grid, for checking the outlines by eye."""
    from PIL import Image

    palette = np.array([
        (20, 60, 140), (40, 110, 200), (20, 150, 160), (200, 230, 255), (150, 190, 230),
        (0, 220, 220), (120, 80, 220), (70, 70, 90), (230, 120, 200),
        (220, 60, 50), (240, 160, 40), (60, 170, 70), (240, 220, 80), (150, 90, 50),
        (250, 130, 110), (245, 245, 245),
    ], dtype=np.uint8)
    img = Image.fromarray(palette[grid])
    img.resize((img.width * 2, img.height * 2), Image.NEAREST).save(path)


def main() -> None:
    grid = build()
    REGIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(REGIONS_PATH, grid=grid, names=np.array(NAMES))
    print(f"Saved {REGIONS_PATH} ({REGIONS_PATH.stat().st_size / 1e3:.1f} kB, "
          f"{grid.shape[1]}x{grid.shape[0]} cells)")
    for name in NAMES:
        print(f"  {name:11s} {100 * np.mean(grid == ID[name]):5.1f}% of cells")
    if len(sys.argv) > 1:
        save_preview(grid, sys.argv[1])
        print(f"Preview written to {sys.argv[1]}")


if __name__ == "__main__":
    main()
