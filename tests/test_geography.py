import pytest

from iss_display.data.geography import get_common_area_name, region_names

PLACES = [
    # Continents
    ("Paris", 48.85, 2.35, "Europe"),
    ("Moscow", 55.75, 37.62, "Europe"),
    ("Reykjavik area", 64.9, -18.5, "Europe"),
    ("Tokyo", 35.68, 139.76, "Asia"),
    ("Riyadh", 24.7, 46.7, "Asia"),
    ("Tehran", 35.7, 51.4, "Asia"),
    ("Ankara", 39.9, 32.9, "Asia"),
    ("Novosibirsk", 55.0, 82.9, "Asia"),
    ("Borneo", 0.5, 114.0, "Asia"),
    ("New York", 40.71, -74.00, "N. America"),
    ("Guatemala", 15.5, -90.3, "N. America"),
    ("Greenland", 72.0, -40.0, "N. America"),
    ("Bogota", 4.6, -74.1, "S. America"),
    ("Brasilia", -15.8, -47.9, "S. America"),
    ("Cairo", 30.0, 31.2, "Africa"),
    ("Kinshasa", -4.3, 15.3, "Africa"),
    ("Madagascar", -19.0, 46.7, "Africa"),
    ("Alice Springs", -23.7, 133.9, "Australia"),
    ("New Guinea", -6.0, 144.0, "Australia"),
    ("South Pole", -89.0, 0.0, "Antarctica"),
    # Oceans
    ("mid Atlantic", 0.0, -30.0, "Atlantic"),
    ("Gulf of Guinea", 0.0, 0.0, "Atlantic"),
    ("Bermuda", 32.3, -64.8, "Atlantic"),
    ("Gulf of Mexico", 25.0, -90.0, "Atlantic"),
    ("mid Pacific", 0.0, -160.0, "Pacific"),
    ("north-west Pacific", 35.0, 170.0, "Pacific"),
    ("off Chile", -20.0, -75.0, "Pacific"),
    ("off Panama", 6.0, -80.0, "Pacific"),
    ("Tasman Sea", -40.0, 160.0, "Pacific"),
    ("South China Sea", 12.0, 114.0, "Pacific"),
    ("mid Indian", -20.0, 80.0, "Indian"),
    ("Arabian Sea", 15.0, 65.0, "Indian"),
    ("Red Sea", 20.0, 38.5, "Indian"),
    ("Arctic Ocean", 85.0, 0.0, "Arctic"),
    ("Southern Ocean", -65.0, 100.0, "Southern"),
    # Seas
    ("Ionian Sea", 35.5, 18.0, "Med. Sea"),
    ("off Algiers", 37.75, 3.0, "Med. Sea"),
    ("Caribbean", 15.5, -75.0, "Caribbean"),
    ("Black Sea", 43.0, 34.0, "Black Sea"),
    ("Caspian Sea", 42.0, 50.5, "Caspian"),
]


@pytest.mark.parametrize("place,lat,lon,expected", PLACES, ids=[p[0] for p in PLACES])
def test_region_lookup(place, lat, lon, expected):
    assert get_common_area_name(lat, lon) == expected


def test_lookup_covers_the_whole_globe():
    names = set(region_names())
    for lat in (-90.0, -51.6, 0.0, 51.6, 90.0):
        for lon in (-180.0, -179.99, 0.0, 179.99, 180.0):
            assert get_common_area_name(lat, lon) in names


def test_date_line_is_seamless():
    assert get_common_area_name(0.0, 180.0) == get_common_area_name(0.0, -180.0) == "Pacific"
