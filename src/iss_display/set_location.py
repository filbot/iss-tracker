"""Sets the home location in .env, for the NEXT PASS countdown.

Takes a latitude and longitude, a place name such as "Portland, OR", or a
postal code. Coordinates are used as typed. Anything else is looked up with
OpenStreetMap's Nominatim service, which is the only time this sends
anything over the network.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import requests

_LOOKUP_URL = "https://nominatim.openstreetmap.org/search"
# Nominatim's usage policy asks each application to name itself.
_USER_AGENT = "iss-display-set-location/0.1"
_TIMEOUT = (20, 10)   # (connect, read) seconds; see iss_client.py for why 20
_MAX_MATCHES = 5

# A looked-up town or postal code is an area, not a point, and one
# hundredth of a degree (about 1 km) moves a pass by well under a second.
_LOOKUP_DECIMALS = 2
_TYPED_DECIMALS = 4

# Above this latitude the ISS never climbs 10 degrees over the horizon.
_NO_PASS_LATITUDE = 64.0

_US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "PR": "Puerto Rico", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_ENDS_IN_STATE = re.compile(r"[,\s]\s*([A-Za-z]{2})\s*$")

_COMMENT = "# Home location for the NEXT PASS countdown"
_NUMBER = r"([+-]?\d+(?:\.\d+)?)\s*°?\s*([NSEWnsew])?"
_COORDINATES = re.compile(rf"^\s*{_NUMBER}\s*[,;\s]\s*{_NUMBER}\s*$")
_ACTIVE = re.compile(r"^\s*(?:export\s+)?(HOME_LAT|HOME_LON)\s*=")
_COMMENTED = re.compile(r"^\s*#\s*(HOME_LAT|HOME_LON)\s*=")


class LocationError(Exception):
    """A problem to show the user as one line, without a traceback."""


@dataclass(frozen=True)
class Place:
    latitude: float
    longitude: float
    name: str


def parse_coordinates(text: str) -> Optional[Tuple[float, float]]:
    """(latitude, longitude) if text is a pair of numbers, else None.

    Accepts "37.77 -122.42", "37.77, -122.42" and "37.77N 122.42W", with
    the pair in either order when both carry a compass letter. Raises
    LocationError for a pair of numbers that can't be a position.
    """
    match = _COORDINATES.match(text)
    if not match:
        return None
    first, first_letter, second, second_letter = match.groups()
    values = [float(first), float(second)]
    letters = [(first_letter or "").upper(), (second_letter or "").upper()]

    for value, letter in zip(values, letters):
        if letter and value < 0:
            raise LocationError(
                f"Use a minus sign or a compass letter, not both: {text.strip()!r}")
    if bool(letters[0]) != bool(letters[1]):
        raise LocationError(
            f"Give a compass letter for both numbers or neither: {text.strip()!r}")
    if letters[0] and letters[1]:
        if (letters[0] in "NS") == (letters[1] in "NS"):
            raise LocationError(
                f"One number must be N or S and the other E or W: {text.strip()!r}")
        if letters[0] in "EW":
            values.reverse()
            letters.reverse()
        if letters[0] == "S":
            values[0] = -values[0]
        if letters[1] == "W":
            values[1] = -values[1]

    latitude, longitude = values
    if not -90.0 <= latitude <= 90.0:
        raise LocationError(
            f"Latitude comes first and must be between -90 and 90, got {latitude:g}")
    if not -180.0 <= longitude <= 180.0:
        raise LocationError(
            f"Longitude must be between -180 and 180, got {longitude:g}")
    return latitude, longitude


def lookup(query: str, *, country: Optional[str] = None,
           session: Optional[requests.Session] = None) -> List[Place]:
    """Places matching a name or postal code, best match first."""
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": str(_MAX_MATCHES),
        "accept-language": "en",
    }
    if country:
        params["countrycodes"] = country.lower()
    http = session or requests.Session()
    try:
        response = http.get(_LOOKUP_URL, params=params,
                            headers={"User-Agent": _USER_AGENT}, timeout=_TIMEOUT)
        response.raise_for_status()
        results = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise LocationError(
            f"The place lookup failed ({type(exc).__name__}). Check the internet "
            f"connection, or give a latitude and longitude instead.") from exc
    if not isinstance(results, list):
        raise LocationError("The place lookup returned something unexpected. "
                            "Give a latitude and longitude instead.")

    places: List[Place] = []
    seen = set()
    for item in results:
        try:
            latitude, longitude = float(item["lat"]), float(item["lon"])
            name = str(item["display_name"])
        except (KeyError, TypeError, ValueError):
            continue
        if name in seen or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            continue
        seen.add(name)
        places.append(Place(round(latitude, _LOOKUP_DECIMALS),
                            round(longitude, _LOOKUP_DECIMALS), name))
    return places


def narrow_by_state(query: str, places: Sequence[Place]) -> List[Place]:
    """Drop matches outside the US state a query ends with, like "Springfield, MA".

    The lookup service reads the two letters loosely and can return the
    same town in another state as well. Nothing is dropped unless a match
    in the named state is among them, so "Berlin, DE" still means Germany.
    """
    match = _ENDS_IN_STATE.search(query)
    state = _US_STATES.get(match.group(1).upper()) if match else None
    if not state:
        return list(places)
    in_state = [p for p in places if p.name.endswith(f"{state}, United States")]
    return in_state or list(places)


def _format(value: float) -> str:
    value = round(value, _TYPED_DECIMALS) + 0.0   # + 0.0 turns -0.0 into 0.0
    text = f"{value:.{_TYPED_DECIMALS}f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def read_home(env_path: Path) -> Optional[Tuple[str, str]]:
    """The HOME_LAT and HOME_LON values in the file, as written, if both are set."""
    found = {}
    try:
        lines = env_path.read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        match = _ACTIVE.match(line)
        if match:
            found[match.group(1)] = line.split("=", 1)[1].strip().strip("'\"")
    if found.get("HOME_LAT") and found.get("HOME_LON"):
        return found["HOME_LAT"], found["HOME_LON"]
    return None


def write_home(env_path: Path, home: Optional[Tuple[float, float]]) -> None:
    """Set HOME_LAT and HOME_LON in the file, or remove them when home is None.

    Every other line is kept as it is. Existing settings are replaced
    where they stand, the commented-out examples from .env.example are
    filled in, and otherwise the two lines are added at the end.
    """
    env_path = Path(os.path.realpath(env_path))   # keep a symlinked .env a symlink
    try:
        with open(env_path, newline="") as handle:   # newline="" keeps \r\n visible
            original = handle.read()
        mode = env_path.stat().st_mode & 0o777
    except FileNotFoundError:
        original, mode = "", 0o600
    newline = "\r\n" if "\r\n" in original else "\n"
    lines = original.splitlines()

    values = {}
    if home is not None:
        values = {"HOME_LAT": _format(home[0]), "HOME_LON": _format(home[1])}

    # Prefer replacing a live setting; fall back to a commented-out example.
    slots = {}
    for pattern in (_ACTIVE, _COMMENTED):
        for index, line in enumerate(lines):
            match = pattern.match(line)
            if match and match.group(1) not in slots:
                slots[match.group(1)] = index

    result: List[str] = []
    removed = False
    for index, line in enumerate(lines):
        active = _ACTIVE.match(line)
        key = active.group(1) if active else None
        if home is None:
            if active:
                if result and result[-1] == _COMMENT:
                    result.pop()
                removed = True
                continue
        elif any(slots.get(name) == index for name in values):
            name = next(n for n in values if slots[n] == index)
            result.append(f"{name}={values[name]}")
            continue
        elif key:
            continue   # a duplicate of a setting already replaced above
        result.append(line)

    while removed and result and not result[-1].strip():
        result.pop()   # the blank line that set the removed block apart

    missing = [name for name in values if name not in slots]
    if missing:
        if result and result[-1].strip():
            result.append("")
        if len(missing) == len(values):
            result.append(_COMMENT)
        result.extend(f"{name}={values[name]}" for name in missing)

    text = newline.join(result)
    if text:
        text += newline

    # Write beside the file and swap it in, so a power cut can't leave
    # the settings file half written.
    env_path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=env_path.parent, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", newline="") as temp:
            temp.write(text)
            temp.flush()
            os.fsync(temp.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, env_path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def default_env_path() -> Path:
    """The .env the app reads: the one here, else the one in the project folder."""
    here = Path.cwd() / ".env"
    project = Path(__file__).resolve().parents[2]
    in_project = project / ".env" if (project / "pyproject.toml").exists() else None
    for candidate in (here, in_project):
        if candidate is not None and candidate.exists():
            return candidate
    return in_project or here


def _choose(places: Sequence[Place], *, assume_yes: bool) -> Optional[Place]:
    if len(places) == 1 or assume_yes:
        return places[0]
    print("More than one place matches:")
    for number, place in enumerate(places, 1):
        print(f"  {number}. {place.name}  ({_format(place.latitude)}, {_format(place.longitude)})")
    if not sys.stdin.isatty():
        raise LocationError(
            "Add the state or country to narrow it down, or use --yes to take the first.")
    while True:
        try:
            answer = input(f"Which one? [1-{len(places)}, Enter to cancel] ").strip()
        except EOFError:
            return None
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(places):
            return places[int(answer) - 1]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="iss-set-location",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Set your home location for the NEXT PASS countdown.",
        epilog="examples:\n"
               "  iss-set-location 37.77 -122.42\n"
               '  iss-set-location "Portland, OR"\n'
               "  iss-set-location 97201 --country us\n"
               "  iss-set-location            (asks where you are)\n\n"
               "A place name or postal code is sent to OpenStreetMap to be looked up.\n"
               "Coordinates are used as typed, and nothing is sent anywhere.")
    parser.add_argument("place", nargs="*",
                        help="latitude and longitude, a city and state, or a postal code")
    parser.add_argument("--country", metavar="CODE",
                        help="only match places in this country, e.g. us, ca, gb")
    parser.add_argument("--yes", action="store_true",
                        help="take the first match without asking")
    parser.add_argument("--show", action="store_true", help="print the current home location")
    parser.add_argument("--clear", action="store_true", help="remove the home location")
    parser.add_argument("--env-file", type=Path, metavar="PATH",
                        help="settings file to change (default: the app's .env)")
    args = parser.parse_args(argv)
    env_path = (args.env_file or default_env_path()).expanduser()

    try:
        if args.show:
            current = read_home(env_path)
            print(f"Home location: {current[0]}, {current[1]}  ({env_path})" if current
                  else f"No home location is set in {env_path}")
            return 0
        if args.clear:
            write_home(env_path, None)
            print(f"Home location removed from {env_path}")
            _print_restart_hint()
            return 0

        query = " ".join(args.place).strip()
        if not query:
            if not sys.stdin.isatty():
                parser.error("give a latitude and longitude, a city and state, or a postal code")
            query = input("Where are you? (city and state, postal code, "
                          "or latitude and longitude): ").strip()
            if not query:
                return 1

        coordinates = parse_coordinates(query)
        if coordinates is not None:
            place = Place(coordinates[0], coordinates[1], "")
        else:
            places = narrow_by_state(query, lookup(query, country=args.country))
            if not places:
                raise LocationError(
                    f"No place found for {query!r}. Check the spelling, add the state "
                    f"or country, or give a latitude and longitude instead.")
            chosen = _choose(places, assume_yes=args.yes)
            if chosen is None:
                print("Nothing changed.")
                return 1
            place = chosen

        write_home(env_path, (place.latitude, place.longitude))
    except LocationError as exc:
        sys.stdout.flush()   # keep a list of matches above the error when piped
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Error: could not update {env_path}: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nNothing changed.")
        return 1

    where = f"  ({place.name})" if place.name else ""
    print(f"Home location set to {_format(place.latitude)}, {_format(place.longitude)}{where}")
    print(f"Saved in {env_path}")
    if abs(place.latitude) > _NO_PASS_LATITUDE:
        print("Note: this far from the equator the ISS never climbs high enough to "
              "count as a pass, so the display will keep showing the UTC clock.")
    _print_restart_hint()
    return 0


def _print_restart_hint() -> None:
    print("Restart the display to use it:  systemctl --user restart iss-display")


if __name__ == "__main__":
    sys.exit(main())
