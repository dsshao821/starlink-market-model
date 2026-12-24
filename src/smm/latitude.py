"""Weekend 7: how many Starlink satellites are overhead at a given latitude, relative to another.

A satellite in a circular orbit of inclination i spends its time unevenly between the equator and
latitude i: its ground track runs fastest across the equator and lingers near the turn-around
latitude. Over a day the fraction of time it spends south of latitude p is

    F(p) = 1/2 + asin(sin p / sin i) / pi        for |p| <= i (0 below -i, 1 above i)

(for a retrograde orbit, i > 90, use 180 - i). A dish can use any satellite within a footprint
around it, so the density that matters is the satellites over a band of latitude around the dish,
per unit of the Earth's area in that band:

    density(p) = sum over shells of N x (F(p + w) - F(p - w)) / (sin(p + w) - sin(p - w))

where w is the footprint radius in degrees of latitude, from the shell altitude and the lowest
elevation a dish uses. The capacity model scales its per-cell ceiling by density(lat) / density(ref).

The shell counts come from the daily CelesTrak snapshot (smm.celestrak, branch celestrak-snapshots).
This is a supply proxy only: it says how many satellites pass over, not how much of their capacity
is free.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

EARTH_RADIUS_KM = 6378.137


def footprint_deg(altitude_km: float, min_elevation_deg: float) -> float:
    """Earth central angle (degrees) from a dish to the farthest satellite it can use."""
    e = math.radians(min_elevation_deg)
    return math.degrees(math.acos(EARTH_RADIUS_KM * math.cos(e) / (EARTH_RADIUS_KM + altitude_km)) - e)


def _time_south_of(p_deg: float, inclination_deg: float) -> float:
    """Fraction of an orbit spent south of latitude p."""
    i = inclination_deg if inclination_deg <= 90 else 180 - inclination_deg
    if p_deg <= -i:
        return 0.0
    if p_deg >= i:
        return 1.0
    return 0.5 + math.asin(math.sin(math.radians(p_deg)) / math.sin(math.radians(i))) / math.pi


def density(lat_deg: float, shells: list[tuple[float, float]], window_deg: float) -> float:
    """Relative satellite density over a dish at lat_deg. shells: (inclination degrees, satellites)."""
    lo, hi = max(lat_deg - window_deg, -90.0), min(lat_deg + window_deg, 90.0)
    area = math.sin(math.radians(hi)) - math.sin(math.radians(lo))
    total = sum(n * (_time_south_of(hi, i) - _time_south_of(lo, i)) for i, n in shells)
    return total / area


def factor(lat_deg: float, ref_lat_deg: float, shells: list[tuple[float, float]], window_deg: float) -> float:
    """density(lat) / density(ref): above 1 means more satellites overhead than at the reference latitude."""
    ref = density(ref_lat_deg, shells, window_deg)
    if ref <= 0:
        raise ValueError(f"No satellites over the reference latitude {ref_lat_deg}")
    return density(lat_deg, shells, window_deg) / ref


def read_shells(path: Path, min_altitude_km: float) -> tuple[list[tuple[float, float]], str]:
    """(inclination, satellites) per inclination band at operating altitude, and the snapshot date,
    from starlink_shells_latest.csv."""
    if not path.exists():
        raise SystemExit(
            f"{path} is missing. Run `make celestrak-latest` to copy the newest snapshot from the "
            "celestrak-snapshots branch (the daily celestrak workflow writes it).")
    bands: dict[str, list[float]] = {}
    date = ""
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            date = r.get("date") or date
            if float(r["altitude_from_km"]) < min_altitude_km:
                continue
            n, inc = float(r["satellites"]), float(r["mean_inclination"])
            acc = bands.setdefault(r["inclination_band"], [0.0, 0.0])
            acc[0] += n
            acc[1] += n * inc
    shells = [(s / n, n) for n, s in bands.values() if n > 0]
    if not shells:
        raise SystemExit(f"{path} has no satellites at operating altitude")
    return shells, date
