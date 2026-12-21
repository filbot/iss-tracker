"""Where the ISS is, computed from its orbital elements.

A two-line element set (TLE) describes the orbit at one moment. SGP4, the
standard model those elements are published for, propagates them to any
other moment, so the position comes from arithmetic and the clock instead
of a network request. This is the same calculation the position APIs run
on their servers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from sgp4.api import Satrec

ISS_NORAD_ID = 25544

# WGS84 ellipsoid
_EARTH_RADIUS_KM = 6378.137
_FLATTENING = 1 / 298.257223563
_ECC_SQ = _FLATTENING * (2 - _FLATTENING)

_UNIX_EPOCH_JD = 2440587.5
_SEC_PER_DAY = 86400.0


class OrbitError(ValueError):
    """The element set is malformed, isn't the ISS, or can't be propagated."""


@dataclass(frozen=True)
class Subpoint:
    latitude: float       # degrees, geodetic, north positive
    longitude: float      # degrees, east positive, -180..180
    altitude_km: float    # above the WGS84 ellipsoid
    velocity_kmh: float   # orbital speed


def _checksum_ok(line: str) -> bool:
    """TLE line checksum: digits add their value, minus signs add one."""
    total = sum(int(c) if c.isdigit() else (c == '-') for c in line[:68])
    return line[68].isdigit() and total % 10 == int(line[68])


def _gmst(jd_ut1: float) -> float:
    """Greenwich mean sidereal time in radians (IAU 1982)."""
    t = (jd_ut1 - 2451545.0) / 36525.0
    seconds = (67310.54841 + (876600 * 3600 + 8640184.812866) * t
               + 0.093104 * t * t - 6.2e-6 * t ** 3)
    return math.radians((seconds % _SEC_PER_DAY) / 240.0)


class Orbit:
    """A validated ISS element set that can be asked for a position."""

    def __init__(self, line1: str, line2: str):
        line1, line2 = line1.strip(), line2.strip()
        if (len(line1) != 69 or len(line2) != 69
                or not line1.startswith("1 ") or not line2.startswith("2 ")):
            raise OrbitError("not a two-line element set")
        if not (_checksum_ok(line1) and _checksum_ok(line2)):
            raise OrbitError("element set fails its checksum")
        self.line1, self.line2 = line1, line2
        try:
            self._sat = Satrec.twoline2rv(line1, line2)
        except Exception as e:
            raise OrbitError(f"unreadable element set: {e}") from e
        if self._sat.satnum != ISS_NORAD_ID:
            raise OrbitError(f"element set is for object {self._sat.satnum}, not the ISS")
        # Unix time the elements describe; accuracy fades with distance from it
        self.epoch = (self._sat.jdsatepoch - _UNIX_EPOCH_JD + self._sat.jdsatepochF) * _SEC_PER_DAY
        self.subpoint(self.epoch)  # raises OrbitError if SGP4 rejects the elements

    def subpoint(self, unix_time: float) -> Subpoint:
        """The point on the ground below the ISS at a UTC Unix time."""
        days, seconds = divmod(unix_time, _SEC_PER_DAY)
        jd, fraction = _UNIX_EPOCH_JD + days, seconds / _SEC_PER_DAY
        error, position, velocity = self._sat.sgp4(jd, fraction)
        if error != 0:
            raise OrbitError(f"SGP4 error {error} propagating to {unix_time:.0f}")

        # SGP4 works in an Earth-centred frame fixed to the stars; turn it
        # with the Earth to get a longitude, then fit the ellipsoid.
        x, y, z = position
        lon = math.degrees(math.atan2(y, x) - _gmst(jd + fraction))
        lon = (lon + 180.0) % 360.0 - 180.0

        p = math.hypot(x, y)
        lat = math.atan2(z, p * (1 - _ECC_SQ))
        for _ in range(5):  # converges to under a millimetre in three
            sin_lat = math.sin(lat)
            n = _EARTH_RADIUS_KM / math.sqrt(1 - _ECC_SQ * sin_lat * sin_lat)
            lat = math.atan2(z + _ECC_SQ * n * sin_lat, p)
        altitude = p / math.cos(lat) - n

        speed = math.sqrt(sum(c * c for c in velocity)) * 3600.0
        return Subpoint(math.degrees(lat), lon, altitude, speed)


__all__ = ["ISS_NORAD_ID", "Orbit", "OrbitError", "Subpoint"]
