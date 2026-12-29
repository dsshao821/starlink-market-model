"""Weekend 8: the county tier map in the README, as one SVG drawn from the committed site data.

Reads site/static/counties.geojson (county outlines), site/sources/counties/county_score.csv (tiers),
site/sources/meta/build_info.csv (build date, capacity states) and the tier colours in
site/components/tierColors.js, so the picture matches the live site's map and is redrawn by `make tier-map`
after a rebuild. No new dependencies: an Albers equal-area projection for the lower 48, with Alaska, Hawaii and
Puerto Rico moved and scaled into insets, as most US maps do.

    python -m smm.tier_map                writes docs/tier-map.svg
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path

from smm.paths import ROOT

SITE = ROOT / "site"
OUT = ROOT / "docs" / "tier-map.svg"
TIER_ORDER = ("Push", "Grow", "Hold", "Low priority", "Insufficient data")
TIER_LABELS = {"Insufficient data": "Not scored"}
WIDTH = 960.0

# Albers equal-area conic: (standard parallel 1, standard parallel 2, origin latitude, central longitude)
PROJECTIONS = {
    "conus": (29.5, 45.5, 37.5, -96.0),
    "AK": (55.0, 65.0, 50.0, -154.0),
    "HI": (8.0, 18.0, 3.0, -157.0),
    "PR": (8.0, 18.0, 18.0, -66.5),
}
STATE_FIPS = {"02": "AK", "15": "HI", "72": "PR"}
HI_MIN_LON = -161.0
# inset scale relative to the lower 48, and where each inset's top-left corner goes (as a share of the map)
INSETS = {"AK": (0.35, 0.01, 0.70), "HI": (1.0, 0.25, 0.80), "PR": (1.6, 0.86, 0.86)}


def tier_colors(path: Path = SITE / "components" / "tierColors.js") -> dict[str, str]:
    """The site's tier colours, read from its one source so the README map can't drift from the site's."""
    block = re.search(r"TIER_COLORS\s*=\s*\{(.*?)\}", path.read_text(), re.S)
    if not block:
        raise SystemExit(f"No TIER_COLORS in {path}")
    return {k: v for k, v in re.findall(r"'?([A-Za-z ]+?)'?\s*:\s*'(#[0-9a-fA-F]{6})'", block.group(1))}


def albers(params: tuple[float, float, float, float]):
    p1, p2, p0, l0 = (math.radians(v) for v in params)
    n = (math.sin(p1) + math.sin(p2)) / 2
    c = math.cos(p1) ** 2 + 2 * n * math.sin(p1)
    rho0 = math.sqrt(c - 2 * n * math.sin(p0)) / n

    def project(lon: float, lat: float) -> tuple[float, float]:
        rho = math.sqrt(c - 2 * n * math.sin(math.radians(lat))) / n
        theta = n * (math.radians(lon) - l0)
        return rho * math.sin(theta), -(rho0 - rho * math.cos(theta))   # y grows downward, as in SVG

    return project


def _rings(geom: dict) -> list[list]:
    if geom["type"] == "Polygon":
        return list(geom["coordinates"])
    return [ring for poly in geom["coordinates"] for ring in poly]


def _region(fips: str) -> str:
    return STATE_FIPS.get(fips[:2], "conus")


def project_features(features: list[dict]) -> dict[str, list[tuple[str, list[list[tuple[float, float]]]]]]:
    """Each feature's rings in its region's projection (not yet scaled): {region: [(fips, rings)]}."""
    proj = {k: albers(v) for k, v in PROJECTIONS.items()}
    out: dict[str, list] = {k: [] for k in PROJECTIONS}
    for f in features:
        fips = f["properties"]["county_fips"]
        region = _region(fips)
        rings = []
        for ring in _rings(f["geometry"]):
            if region == "HI" and min(lon for lon, _ in ring) < HI_MIN_LON:
                continue   # the far Northwestern Hawaiian Islands would stretch the inset across the map
            # the western Aleutians sit past 180 degrees; keep Alaska in one piece
            pts = [proj[region](lon - 360 if region == "AK" and lon > 0 else lon, lat) for lon, lat in ring]
            rings.append(pts)
        out[region].append((fips, rings))
    return out


def _bbox(items) -> tuple[float, float, float, float]:
    xs = [x for _, rings in items for ring in rings for x, _ in ring]
    ys = [y for _, rings in items for ring in rings for _, y in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _path(rings, sx: float, ox: float, oy: float, minx: float, miny: float) -> str:
    parts = []
    for ring in rings:
        pts, last = [], None
        for x, y in ring:
            p = (round((x - minx) * sx + ox, 1), round((y - miny) * sx + oy, 1))
            if p != last:
                pts.append(p)
                last = p
        if len(pts) >= 3:
            parts.append("M" + "L".join(f"{x:g},{y:g}" for x, y in pts) + "Z")
    return "".join(parts)


def render(geojson: dict, tiers: dict[str, str], colors: dict[str, str], info: dict) -> str:
    regions = project_features(geojson["features"])
    minx, miny, maxx, maxy = _bbox(regions["conus"])
    scale = (WIDTH - 20) / (maxx - minx)
    map_h = (maxy - miny) * scale + 20
    paths: list[tuple[str, str]] = []   # (tier, d)

    def place(items, sx, ox, oy, bx, by):
        for fips, rings in items:
            d = _path(rings, sx, ox, oy, bx, by)
            if d:
                paths.append((tiers.get(fips, "Insufficient data"), d))

    place(regions["conus"], scale, 10, 10, minx, miny)
    for region, (rel, fx, fy) in INSETS.items():
        if regions[region]:
            bx, by, _, _ = _bbox(regions[region])
            place(regions[region], scale * rel, WIDTH * fx, map_h * fy, bx, by)

    counts = {t: 0 for t in TIER_ORDER}
    for fips, t in tiers.items():
        counts[t] = counts.get(t, 0) + 1
    legend_y = map_h + 18
    height = legend_y + 40
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH:g} {height:.0f}" '
           f'width="{WIDTH:g}" height="{height:.0f}" role="img" '
           f'aria-label="Map of US counties by sales tier: Push, Grow, Hold and Low priority">',
           '<title>Starlink market model: county tiers</title>']
    for tier in TIER_ORDER:
        ds = [d for t, d in paths if t == tier]
        if ds:
            out.append(f'<path fill="{colors.get(tier, "#334155")}" stroke="#ffffff" stroke-width="0.25" '
                       f'stroke-linejoin="round" d="{"".join(ds)}"/>')
    x = 10.0
    text_style = 'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="13" fill="#8b949e"'
    for tier in TIER_ORDER:
        if not counts.get(tier):
            continue
        label = f"{TIER_LABELS.get(tier, tier)} ({counts[tier]:,})"
        out.append(f'<rect x="{x:g}" y="{legend_y - 11:g}" width="12" height="12" rx="2" fill="{colors.get(tier)}"/>')
        out.append(f'<text x="{x + 17:g}" y="{legend_y:g}" {text_style}>{label}</text>')
        x += 17 + 6.6 * len(label) + 16
    codes = info.get("capacity_states", "").split()
    states = ", ".join(codes[:-1]) + " and " + codes[-1] if len(codes) > 1 else "".join(codes)
    note = f"Hold is modelled only in {states}. " if states else ""
    out.append(f'<text x="10" y="{legend_y + 22:g}" {text_style} font-size="11">{note}Build of '
               f'{info.get("built_on", "")}. Unofficial; not affiliated with SpaceX or Starlink.</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    geojson = json.loads((SITE / "static" / "counties.geojson").read_text())
    with open(SITE / "sources" / "counties" / "county_score.csv", newline="") as fh:
        tiers = {r["county_fips"]: r["tier"] for r in csv.DictReader(fh)}
    with open(SITE / "sources" / "meta" / "build_info.csv", newline="") as fh:
        info = next(csv.DictReader(fh))
    svg = render(geojson, tiers, tier_colors(), info)
    args.out.write_text(svg)
    print(f"Wrote {args.out} ({len(svg) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
