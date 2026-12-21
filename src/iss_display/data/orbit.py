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
from typing import Optional, Tuple

import numpy as np
from sgp4.api import Satrec

ISS_NORAD_ID = 25544

# WGS84 ellipsoid
_EARTH_RADIUS_KM = 6378.137
_FLATTENING = 1 / 298.257223563
_ECC_SQ = _FLATTENING * (2 - _FLATTENING)

_UNIX_EPOCH_JD = 2440587.5
_SEC_PER_DAY = 86400.0

# Pass search: how finely to sample the sky, and how much to compute at a
# time. Passes above 10° last up to seven minutes; one short enough to
# fall between 20 s samples only grazes the threshold. Three hours is one vectorised call of about
# 3 ms on a Pi 3, short enough not to hold up the render thread.
_PASS_STEP_SEC = 20.0
_PASS_CHUNK_SEC = 3 * 3600.0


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


def _gmst(jd_ut1):
    """Greenwich mean sidereal time in radians (IAU 1982). Takes a float
    or a numpy array."""
    t = (jd_ut1 - 2451545.0) / 36525.0
    seconds = (67310.54841 + (876600 * 3600 + 8640184.812866) * t
               + 0.093104 * t * t - 6.2e-6 * t ** 3)
    return (seconds % _SEC_PER_DAY) / 240.0 * (math.pi / 180.0)


class Orbit:
    """A validated ISS element set that can be asked for a position.

    One instance must not be used from two threads at once: the SGP4
    object underneath keeps working state between calls.
    """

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

    def elevation(self, latitude: float, longitude: float, unix_times) -> np.ndarray:
        """How high the ISS stands in the sky of an observer at sea level,
        in degrees above the horizon (negative = below it), at each time.
        Times SGP4 can't reach come back as NaN."""
        times = np.atleast_1d(np.asarray(unix_times, dtype=float))
        days, seconds = np.divmod(times, _SEC_PER_DAY)
        jd, fraction = _UNIX_EPOCH_JD + days, seconds / _SEC_PER_DAY
        error, position, _ = self._sat.sgp4_array(jd, fraction)

        # Station in Earth-fixed coordinates
        theta = _gmst(jd + fraction)
        cos_t, sin_t = np.cos(theta), np.sin(theta)
        x = position[:, 0] * cos_t + position[:, 1] * sin_t
        y = -position[:, 0] * sin_t + position[:, 1] * cos_t
        z = position[:, 2]

        # Observer on the ellipsoid, and the direction "up" from there
        phi, lam = math.radians(latitude), math.radians(longitude)
        up = (math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi))
        n = _EARTH_RADIUS_KM / math.sqrt(1 - _ECC_SQ * math.sin(phi) ** 2)
        dx = x - n * up[0]
        dy = y - n * up[1]
        dz = z - n * (1 - _ECC_SQ) * up[2]

        distance = np.sqrt(dx * dx + dy * dy + dz * dz)
        elevation = np.degrees(np.arcsin((dx * up[0] + dy * up[1] + dz * up[2]) / distance))
        elevation[np.asarray(error) != 0] = np.nan
        return elevation

    def next_pass(self, latitude: float, longitude: float, start: float, *,
                  min_elevation: float = 10.0,
                  horizon_sec: float = 3 * _SEC_PER_DAY) -> Optional[Tuple[float, float]]:
        """The next time the ISS is above min_elevation for an observer:
        (rise, set) as Unix times, to within a second. rise == start when
        it is already up. None if it doesn't come up within horizon_sec,
        which is always the case above about 64° latitude."""
        def above(times) -> np.ndarray:
            with np.errstate(invalid='ignore'):
                return self.elevation(latitude, longitude, times) >= min_elevation

        def crossing(lo: float, hi: float) -> float:
            """Bisect to the moment the ISS crosses the threshold between
            two times on opposite sides of it."""
            above_hi = bool(above(hi)[0])
            while hi - lo > 0.5:
                mid = (lo + hi) / 2
                if bool(above(mid)[0]) == above_hi:
                    hi = mid
                else:
                    lo = mid
            return hi

        rise = None
        t, end = start, start + horizon_sec
        while rise is None and t < end:
            steps = int(min(_PASS_CHUNK_SEC, end - t) // _PASS_STEP_SEC) + 1
            times = t + _PASS_STEP_SEC * np.arange(steps + 1)
            up = above(times)
            if up.any():
                first = int(np.argmax(up))
                # Chunks share an endpoint, so index 0 is only ever "up"
                # at the very start: the pass is already under way.
                rise = start if first == 0 else crossing(times[first - 1], times[first])
            t = times[-1]
        if rise is None:
            return None

        # The longest possible pass is about eleven minutes
        times = rise + 5.0 * np.arange(1, 241)
        down = np.flatnonzero(~above(times))
        if down.size == 0:
            return rise, float(times[-1])
        last_up = rise if down[0] == 0 else times[down[0] - 1]
        return rise, crossing(float(last_up), float(times[down[0]]))


__all__ = ["ISS_NORAD_ID", "Orbit", "OrbitError", "Subpoint"]
