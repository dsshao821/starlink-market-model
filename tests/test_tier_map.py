"""Weekend 8: the README's tier map."""
import csv
import json

from smm import tier_map
from smm.paths import ROOT


def square(fips, lon, lat, size=1.0):
    ring = [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
    return {"type": "Feature", "properties": {"county_fips": fips},
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def test_colours_come_from_the_site():
    colors = tier_map.tier_colors()
    assert set(tier_map.TIER_ORDER) <= set(colors)
    assert all(v.startswith("#") and len(v) == 7 for v in colors.values())


def test_every_region_is_drawn_and_coloured_by_tier():
    gj = {"type": "FeatureCollection", "features": [
        square("53001", -120, 47), square("13001", -84, 33), square("02020", -150, 61),
        square("02016", 178, 52, 0.5),                       # an Aleutian island past 180 degrees
        square("15001", -156, 19.5), square("15003", -175, 26, 0.2),   # Big Island; a far northwestern islet
        square("72001", -66.5, 18.2, 0.2),
    ]}
    tiers = {"53001": "Hold", "13001": "Push", "02020": "Grow", "02016": "Grow", "15001": "Push",
             "72001": "Low priority"}
    colors = tier_map.tier_colors()
    svg = tier_map.render(gj, tiers, colors, {"capacity_states": "WA GA", "built_on": "2026-12-23"})
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    for tier in ("Push", "Grow", "Hold", "Low priority"):
        assert f'<path fill="{colors[tier]}"' in svg
    assert "Push (2)" in svg and "Hold (1)" in svg and "Hold is modelled only in WA and GA" in svg
    three = tier_map.render(gj, tiers, colors, {"capacity_states": "WA GA CA", "built_on": "2026-12-23"})
    assert "Hold is modelled only in WA, GA and CA" in three
    # every point lands inside the picture
    w, h = (float(v) for v in svg.split('viewBox="0 0 ')[1].split('"')[0].split())
    for d in (seg.split('d="')[1].split('"')[0] for seg in svg.split("<path")[1:]):
        for pt in d.replace("M", " ").replace("L", " ").replace("Z", " ").split():
            x, y = (float(v) for v in pt.split(","))
            assert 0 <= x <= w and 0 <= y <= h
    # the far Northwestern Hawaiian islet is left out; the Aleutian piece stays
    regions = tier_map.project_features(gj["features"])
    assert [f for f, rings in regions["HI"] if rings] == ["15001"]
    assert len(regions["AK"]) == 2 and all(rings for _, rings in regions["AK"])


def test_committed_map_matches_the_committed_build():
    """`make tier-map` (part of `make rebuild`) redraws it after a rebuild."""
    gj = json.loads((ROOT / "site" / "static" / "counties.geojson").read_text())
    with open(ROOT / "site" / "sources" / "counties" / "county_score.csv", newline="") as fh:
        tiers = {r["county_fips"]: r["tier"] for r in csv.DictReader(fh)}
    with open(ROOT / "site" / "sources" / "meta" / "build_info.csv", newline="") as fh:
        info = next(csv.DictReader(fh))
    svg = tier_map.render(gj, tiers, tier_map.tier_colors(), info)
    assert svg == (ROOT / "docs" / "tier-map.svg").read_text(), "docs/tier-map.svg is out of date: run `make tier-map`"
