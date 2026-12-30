"""Export the v1 score for the site (weekend 3).

Reads data/processed/county_score_v1.parquet and the Census county shapes, and writes the
small files the Evidence site in site/ is built from. They are committed, so the site can be
built anywhere (GitHub Actions included) without the raw FCC, ACS or Ookla files:

- site/sources/counties/county_score.csv      one row per county, rounded, with a one-line reason
- site/sources/counties/county_providers.csv  providers by name per county (weekend 5): the largest
                                              terrestrial ones and every satellite one
- site/sources/meta/build_info.csv            as-of dates, sources and counts for the site footer
- site/static/counties.geojson                simplified county outlines for the map
- site/sources/counties/hex_capacity.csv      weekend 7, when `make capacity` has run: one row per (hex, county)
                                              in the capacity states, with homes, unserved homes, BEAD award
                                              counts and the latitude factor. The Hold tier and the MCP what_if
                                              tool are recomputed from it.

county_score.csv is derived from Ookla data, so it is shared under CC BY-NC-SA 4.0 like the other
Ookla-derived tables (see the README's Attribution section). county_providers.csv uses only FCC data.
hex_capacity.csv uses FCC, BEAD (via BroadbandExpanded) and CelesTrak-derived data, not Ookla.
"""
import csv
import datetime as dt
import json
from pathlib import Path

import duckdb
import numpy as np
import shapely
from shapely.geometry import mapping

from smm.ookla_county import read_counties
from smm.paths import PROCESSED, RAW_GEO, ROOT, config

SITE = ROOT / "site"
COUNTY_CSV = SITE / "sources" / "counties" / "county_score.csv"
PROVIDERS_CSV = SITE / "sources" / "counties" / "county_providers.csv"
HEX_CSV = SITE / "sources" / "counties" / "hex_capacity.csv"
META_CSV = SITE / "sources" / "meta" / "build_info.csv"
GEOJSON = SITE / "static" / "counties.geojson"

STATES = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE",
    "11": "DC", "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA",
    "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN",
    "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM",
    "36": "NY", "37": "NC", "38": "ND", "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI",
    "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA",
    "54": "WV", "55": "WI", "56": "WY", "72": "PR",
}

# column in county_score_v1 -> (column in the CSV, decimals; None keeps the value as is)
COLUMNS = {
    "county_fips": ("county_fips", None),
    "county_name": ("county_name", None),
    "tier": ("tier", None),
    "score_rank": ("score_rank", None),
    "score": ("score", 0),
    "fit": ("fit", 3),
    "fit_pct": ("fit_pct", 3),
    "score_pct": ("score_pct", 3),
    "p_need": ("p_need", 3),
    "p_ability": ("p_ability", 3),
    "p_headroom": ("p_headroom", 3),
    "p_market": ("p_market", 3),
    "households": ("households", 0),
    "median_hh_income": ("median_hh_income", 0),
    "satellite_share": ("satellite_share", 4),
    "share_terrestrial_100_20": ("share_terrestrial_100_20", 4),
    "unserved_hh": ("market_hh", 0),
    "unserved_hh_all": ("unserved_hh", 0),
    "rural_share_unserved": ("rural_share_unserved", 3),
    "median_tile_down_mbps": ("median_down_mbps", 1),
    "ookla_tests": ("ookla_tests", 0),
    "has_ookla": ("has_ookla", None),
    # weekend 5: the competitor layer
    "p_competition": ("p_competition", 3),
    "competitive_pressure": ("competitive_pressure", 3),
    "share_cable_100_20": ("share_cable_100_20", 4),
    "share_fiber_100_20": ("share_fiber_100_20", 4),
    "share_fixed_wireless_100_20": ("share_fixed_wireless_100_20", 4),
    "share_cable_or_fiber_100_20": ("share_cable_or_fiber_100_20", 4),
    "terrestrial_providers": ("terrestrial_providers", 0),
    "wireless_carrier_providers": ("wireless_carrier_providers", 0),
    "satellite_share_pre_starlink": ("satellite_share_pre_starlink", 4),
    "satellite_hh_pre_starlink": ("satellite_hh_pre_starlink", 0),
    "satellite_pre_starlink_pct": ("satellite_pre_starlink_pct", 3),
    "conversion_target": ("conversion_target", None),
}

INPUT_NAMES = {"p_need": "need", "p_ability": "ability to pay", "p_headroom": "headroom",
               "p_competition": "competition"}
# weekend 7: county capacity columns (county_capacity.parquet) -> (CSV column, decimals)
CAPACITY_COLUMNS = {
    "tier_v1": ("tier_v1", None),
    "hold_share": ("hold_share", 3),
    "hexes": ("hexes", 0),
    "hold_hexes": ("hold_hexes", 0),
    "unserved_locations": ("unserved_locations", 0),
    "bead_terrestrial": ("bead_terrestrial", 0),
    "bead_fiber": ("bead_fiber", 0),
    "bead_spacex": ("bead_spacex", 0),
    "bead_amazon_leo": ("bead_amazon_leo", 0),
    "bead_terrestrial_unserved": ("bead_terrestrial_unserved", 0),
    "bead_terrestrial_share": ("bead_terrestrial_share", 3),
    "window_closing": ("window_closing", None),
}
HEX_COLUMNS = {"h3": None, "county_fips": None, "state": None, "lat": 4, "lon": 4, "lat_factor": 4,
               "area_scale": 6, "residential": 0, "unserved": 0, "served": 0, "starlink_listed": 0,
               "bead_terrestrial": 0, "bead_terrestrial_unserved": 0, "bead_fiber": 0, "bead_spacex": 0,
               "bead_amazon_leo": 0}

CONVERSION_NOTE = (" It is a conversion target: many homes had satellite internet before Starlink, "
                   "and few can get cable or fiber at 100/20.")


def standing(p: float) -> str:
    """0.92 -> 'top 8%', 0.3 -> 'bottom 30%'. Never 0%, so the floor and the top read sensibly."""
    if p >= 0.5:
        return f"top {max(1, round((1 - p) * 100))}%"
    return f"bottom {max(1, round(p * 100))}%"


def reason(row: dict, income_floor: float) -> str:
    """One plain sentence on why a county lands where it does."""
    if row["tier"] == "Insufficient data":
        missing = [label for col, label in (("households", "households"), ("median_hh_income", "income"),
                                            ("share_terrestrial_100_20", "FCC availability"),
                                            ("satellite_share", "satellite share")) if row[col] is None]
        return f"Not scored: missing {', '.join(missing) or 'an input'}."
    ranked = sorted((c for c in INPUT_NAMES if row.get(c) is not None), key=lambda c: row[c], reverse=True)
    best, worst = ranked[0], ranked[-1]
    text = (f"Strongest input: {INPUT_NAMES[best]} ({standing(row[best])} of counties). "
            f"Weakest: {INPUT_NAMES[worst]} ({standing(row[worst])}).")
    if row["median_hh_income"] < income_floor:
        text += f" Median income is under ${income_floor:,.0f}, so it is Low priority."
    if row.get("conversion_target") is True:
        text += CONVERSION_NOTE
    return text


def capacity_note(row: dict, hold_min_share: float) -> str:
    """Hold and window-closing sentences for a county in the capacity states."""
    text = ""
    if row.get("tier") == "Hold":
        text += (f" Hold: {row['hold_share']:.0%} of its homes without terrestrial 100/20 are in hexes where assumed "
                 f"Starlink demand is over the assumed cell capacity (at least {hold_min_share:.0%} makes a "
                 f"{row['tier_v1']} county Hold).")
    if row.get("window_closing") is True:
        text += (f" Window closing: BEAD will bring fiber or other terrestrial service to "
                 f"{row['bead_terrestrial_share']:.0%} of its unserved homes.")
    return text


def apply_capacity(rows: list[dict], cap: dict[str, dict], cfg: dict) -> None:
    """Add the capacity columns to every county row, and Hold to the tier, in place."""
    min_share = float(cfg["capacity"]["hold_min_share"])
    states = {s.upper() for s in cfg["capacity"]["states"]}
    for row in rows:
        c = cap.get(row["county_fips"])
        row["capacity_modelled"] = c is not None
        for old, (new, d) in CAPACITY_COLUMNS.items():
            row[new] = _round(c[old], d) if c else None
        row["tier_v1"] = row["tier"]
        if c:
            share = c["bead_terrestrial_share"]
            if share is not None and not 0 <= share <= 1:
                raise SystemExit(f"{row['county_fips']}: BEAD share of unserved homes is {share:.3f}, outside 0 to 1. "
                                 f"Rerun `make capacity`: it counts only awards at unserved homes.")
            if c["tier_v1"] != row["tier"]:
                raise SystemExit(f"{row['county_fips']}: county_capacity has tier {c['tier_v1']} but the score has "
                                 f"{row['tier']}. Rerun `make capacity` after `make score`.")
            row["tier"] = c["tier"]
            row["reason"] += capacity_note(row, min_share)
        elif row["state"] in states and row["tier"] != "Insufficient data":
            print(f"WARNING: {row['county_fips']} {row['county_name']} is in a capacity state but has no hexes")


def hex_rows(con: duckdb.DuckDBPyConnection, hex_path) -> list[dict]:
    rel = con.execute(f"SELECT {', '.join(HEX_COLUMNS)} FROM read_parquet(?) ORDER BY h3, county_fips", [str(hex_path)])
    return [{k: _round(v, HEX_COLUMNS[k]) for k, v in zip(HEX_COLUMNS, r)} for r in rel.fetchall()]


def _round(v, digits):
    if v is None or digits is None:
        return v
    if isinstance(v, float) and np.isnan(v):
        return None
    return int(round(v)) if digits == 0 else round(float(v), digits)


def county_rows(con: duckdb.DuckDBPyConnection, score_path, cfg: dict) -> list[dict]:
    rel = con.sql(f"SELECT * FROM read_parquet('{score_path}') ORDER BY score_rank NULLS LAST, county_fips")
    cols = rel.columns
    missing = [c for c in COLUMNS if c not in cols]
    if missing:
        raise SystemExit(f"county_score_v1 lacks columns {missing}; rerun `make score`")
    floor = float(cfg["score_v1"]["income_floor_usd"])
    out = []
    for values in rel.fetchall():
        r = dict(zip(cols, values))
        fips = r["county_fips"]
        if fips[:2] not in STATES:
            raise SystemExit(f"County {fips} ({r['county_name']}) has a state code the site doesn't know")
        row = {new: _round(r[old], d) for old, (new, d) in COLUMNS.items()}
        if row["score_rank"] is not None and row["tier"] == "Insufficient data":
            row["score_rank"] = None
        row["state"] = STATES[fips[:2]]
        row["reason"] = reason(r, floor)
        out.append(row)
    if len({r["county_fips"] for r in out}) != len(out):
        raise SystemExit("county_score_v1 has duplicate counties; rerun `make sanity`")
    return out


PROVIDER_FIELDS = ["county_fips", "provider", "kind", "wireless_carrier", "coverage"]


def write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames or list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def county_geojson(zip_path, keep: set[str], tolerance: float = 0.005, digits: int = 3) -> dict:
    """Simplified outlines for the counties in `keep`. Tolerance and rounding are in degrees."""
    geoids, names, geoms = read_counties(zip_path)
    feats = []
    for gid, name, g in zip(geoids, names, geoms):
        if gid not in keep:
            continue
        s = shapely.simplify(g, tolerance, preserve_topology=True)
        s = shapely.transform(s, lambda xy: np.round(xy, digits))
        if s.is_empty:
            s = g
        feats.append({"type": "Feature", "properties": {"county_fips": gid, "name": name}, "geometry": mapping(s)})
    return {"type": "FeatureCollection", "features": feats}


def provider_rows(con: duckdb.DuckDBPyConnection, providers_path, keep: set[str], per_county: int) -> list[dict]:
    """Each county's largest terrestrial providers (up to per_county) and all its satellite ones."""
    rel = con.execute(f"""
        SELECT county_fips, provider, kind, wireless_carrier, round(coverage, 3) AS coverage
        FROM (SELECT *, row_number() OVER (PARTITION BY county_fips, kind = 'terrestrial'
                                           ORDER BY coverage DESC, provider) AS n
              FROM read_parquet(?))
        WHERE kind <> 'terrestrial' OR n <= ?
        ORDER BY county_fips, kind = 'terrestrial' DESC, coverage DESC, provider""",
                      [str(providers_path), int(per_county)])
    cols = [d[0] for d in rel.description]
    return [r for r in (dict(zip(cols, v)) for v in rel.fetchall()) if r["county_fips"] in keep]


def build_info(rows: list[dict], cfg: dict, today: dt.date, capacity_meta: dict | None = None) -> list[dict]:
    tiers = {}
    for r in rows:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    o, s = cfg["ookla"], cfg["score_v1"]
    comp = cfg["competition"]
    pre = int(comp["pre_starlink_acs_vintage"])
    acs = int(cfg["acs"]["vintage"])
    return [{
        "built_on": today.isoformat(),
        "acs_vintage": f"{acs - 4}-{acs} 5-year",
        "ookla_quarter": f"{o['year']} Q{o['quarter']}",
        "fcc_as_of": str(cfg["fcc"].get("as_of") or ""),
        "counties": len(rows),
        "scored": len(rows) - tiers.get("Insufficient data", 0),
        "push": tiers.get("Push", 0),
        "grow": tiers.get("Grow", 0),
        "low_priority": tiers.get("Low priority", 0),
        "insufficient": tiers.get("Insufficient data", 0),
        "w_need": s["weights"]["need"],
        "w_ability": s["weights"]["ability_to_pay"],
        "w_headroom": s["weights"]["headroom"],
        "urban_weight": s["urban_weight"],
        "income_floor": s["income_floor_usd"],
        "rank_floor": s["rank_floor"],
        # tier rules as used for this build, so anything reading the CSV explains the tiers the data has
        "push_min_score_pct": cfg["tiers"]["push_min_score_pct"],
        "push_min_fit_pct": cfg["tiers"]["push_min_fit_pct"],
        "grow_min_score_pct": cfg["tiers"]["grow_min_score_pct"],
        "grow_min_fit_pct": cfg["tiers"]["grow_min_fit_pct"],
        "grow_any_size_fit_pct": cfg["tiers"]["grow_any_size_fit_pct"],
        # weekend 5: the competitor layer
        "w_competition": s["weights"].get("competition", 0),
        "fixed_wireless_weight": comp["fixed_wireless_weight"],
        "provider_min_coverage": comp["provider_min_coverage"],
        "pre_starlink_acs": f"{pre - 4}-{pre} 5-year",
        "conversion_min_satellite_pct": comp["conversion_min_satellite_pct"],
        "conversion_max_wired_share": comp["conversion_max_wired_share"],
        "conversion_targets": sum(1 for r in rows if r.get("conversion_target") is True),
    } | (capacity_info(rows, cfg, capacity_meta) if capacity_meta is not None else {})]


def capacity_info(rows: list[dict], cfg: dict, meta: dict) -> dict:
    """Weekend 7: the assumptions and sources the Hold tier was built with."""
    cap, lat = cfg["capacity"], cfg["capacity"]["latitude"]
    return {
        "hold": sum(1 for r in rows if r["tier"] == "Hold"),
        "capacity_states": " ".join(meta["states"]),
        "h3_resolution": meta["h3_resolution"],
        "ceiling_subscribers_per_cell": cap["ceiling_subscribers_per_cell"],
        "ceiling_reference_latitude": cap["ceiling_reference_latitude"],
        "take_rate_unserved": cap["take_rate_unserved"],
        "take_rate_served": cap["take_rate_served"],
        "hold_min_share": cap["hold_min_share"],
        "require_low_latency": cap["require_low_latency"],
        "celestrak_snapshot": meta["celestrak_snapshot"],
        "footprint_deg": meta["footprint_deg"],
        "min_elevation_deg": lat["min_elevation_deg"],
        "shells": "; ".join(f"{s['satellites']} at {s['inclination']}" for s in meta["shells"]),
        "window_closing_min_share": cfg["bead"]["window_closing_min_share"],
        "window_closing": sum(1 for r in rows if r.get("window_closing") is True),
        "bead_award_locations": sum(b["awards"] for b in meta["bead"].values()),
        "bead_matched_locations": sum(b["matched"] for b in meta["bead"].values()),
        # terrestrial award homes the FCC map already lists with terrestrial 100/20 (left out of window closing)
        "bead_terrestrial_award_homes": sum(b.get("terrestrial_matched", 0) for b in meta["bead"].values()),
        "bead_terrestrial_at_served": sum(b.get("terrestrial_at_served", 0) for b in meta["bead"].values()),
    }


def export(score_path, shapes_zip, cfg: dict, today: dt.date | None = None,
           county_csv: Path = COUNTY_CSV, meta_csv: Path = META_CSV, geojson: Path = GEOJSON,
           providers_path=None, providers_csv: Path = PROVIDERS_CSV,
           capacity_paths: tuple | None = None, hex_csv: Path = HEX_CSV) -> dict:
    """capacity_paths: (county_capacity.parquet, hex_capacity.parquet, capacity_meta.json) from `make capacity`."""
    con = duckdb.connect()
    rows = county_rows(con, score_path, cfg)
    meta, n_hex = None, 0
    if capacity_paths is not None:
        county_cap, hex_cap, meta_json = capacity_paths
        rel = con.execute("SELECT * FROM read_parquet(?)", [str(county_cap)])
        cols = [d[0] for d in rel.description]
        cap = {r[0]: dict(zip(cols, r)) for r in rel.fetchall()}
        apply_capacity(rows, cap, cfg)
        hexes = hex_rows(con, hex_cap)
        write_csv(hex_csv, hexes, list(HEX_COLUMNS))
        n_hex = len({h["h3"] for h in hexes})
        meta = json.loads(Path(meta_json).read_text())
    write_csv(county_csv, rows)
    n_prov = 0
    if providers_path is not None:
        prov = provider_rows(con, providers_path, {r["county_fips"] for r in rows},
                             cfg["competition"]["providers_per_county"])
        write_csv(providers_csv, prov, PROVIDER_FIELDS)
        n_prov = len(prov)
    write_csv(meta_csv, build_info(rows, cfg, today or dt.date.today(), meta))
    gj = county_geojson(shapes_zip, {r["county_fips"] for r in rows})
    no_shape = sorted({r["county_fips"] for r in rows} - {f["properties"]["county_fips"] for f in gj["features"]})
    geojson.parent.mkdir(parents=True, exist_ok=True)
    geojson.write_text(json.dumps(gj, separators=(",", ":")))
    return {"counties": len(rows), "shapes": len(gj["features"]), "no_shape": no_shape, "provider_rows": n_prov,
            "hexes": n_hex, "hold": sum(1 for r in rows if r["tier"] == "Hold"),
            "geojson_mb": geojson.stat().st_size / 1e6, "csv_mb": county_csv.stat().st_size / 1e6}


def main() -> None:
    cfg = config()
    url = cfg["geo"]["county_shapes_url"]
    shapes = RAW_GEO / url.rsplit("/", 1)[-1]
    if not shapes.exists():
        raise SystemExit(f"{shapes.name} is missing; run `make ookla-county` first")
    providers = PROCESSED / "county_providers.parquet"
    if not providers.exists():
        raise SystemExit(f"{providers.name} is missing; run `make competitors` first")
    cap_files = tuple(PROCESSED / f for f in ("county_capacity.parquet", "hex_capacity.parquet", "capacity_meta.json"))
    if all(f.exists() for f in cap_files):
        if cap_files[0].stat().st_mtime < (PROCESSED / "county_score_v1.parquet").stat().st_mtime:
            raise SystemExit("county_capacity.parquet is older than the score: run `make capacity` again")
    else:
        print("No capacity model (run `make capacity` for the Hold tier); exporting without it")
        cap_files = None
    s = export(PROCESSED / "county_score_v1.parquet", shapes, cfg, providers_path=providers, capacity_paths=cap_files)
    print(f"Wrote {s['counties']} counties to {COUNTY_CSV.relative_to(ROOT)} ({s['csv_mb']:.1f} MB)")
    print(f"Wrote {s['provider_rows']} county-provider rows to {PROVIDERS_CSV.relative_to(ROOT)} "
          f"({PROVIDERS_CSV.stat().st_size / 1e6:.1f} MB)")
    print(f"Wrote {s['shapes']} outlines to {GEOJSON.relative_to(ROOT)} ({s['geojson_mb']:.1f} MB)")
    if cap_files:
        print(f"Wrote {s['hexes']} hexes to {HEX_CSV.relative_to(ROOT)} ({HEX_CSV.stat().st_size / 1e6:.1f} MB); "
              f"{s['hold']} counties are Hold")
    if s["no_shape"]:
        print(f"WARNING: {len(s['no_shape'])} counties have no outline on the map: {s['no_shape'][:10]}")


if __name__ == "__main__":
    main()
