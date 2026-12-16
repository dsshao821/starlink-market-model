"""Export the v1 score for the site (weekend 3).

Reads data/processed/county_score_v1.parquet and the Census county shapes, and writes the
small files the Evidence site in site/ is built from. They are committed, so the site can be
built anywhere (GitHub Actions included) without the raw FCC, ACS or Ookla files:

- site/sources/counties/county_score.csv   one row per county, rounded, with a one-line reason
- site/sources/meta/build_info.csv          as-of dates, sources and counts for the site footer
- site/static/counties.geojson              simplified county outlines for the map

The CSV is derived from Ookla data, so it is shared under CC BY-NC-SA 4.0 like the other
Ookla-derived tables (see the README's Attribution section).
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
}

INPUT_NAMES = {"p_need": "need", "p_ability": "ability to pay", "p_headroom": "headroom"}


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
    ranked = sorted(INPUT_NAMES, key=lambda c: row[c], reverse=True)
    best, worst = ranked[0], ranked[-1]
    text = (f"Strongest input: {INPUT_NAMES[best]} ({standing(row[best])} of counties). "
            f"Weakest: {INPUT_NAMES[worst]} ({standing(row[worst])}).")
    if row["median_hh_income"] < income_floor:
        text += f" Median income is under ${income_floor:,.0f}, so it is Low priority."
    return text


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


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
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


def build_info(rows: list[dict], cfg: dict, today: dt.date) -> list[dict]:
    tiers = {}
    for r in rows:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    o, s = cfg["ookla"], cfg["score_v1"]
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
    }]


def export(score_path, shapes_zip, cfg: dict, today: dt.date | None = None,
           county_csv: Path = COUNTY_CSV, meta_csv: Path = META_CSV, geojson: Path = GEOJSON) -> dict:
    rows = county_rows(duckdb.connect(), score_path, cfg)
    write_csv(county_csv, rows)
    write_csv(meta_csv, build_info(rows, cfg, today or dt.date.today()))
    gj = county_geojson(shapes_zip, {r["county_fips"] for r in rows})
    no_shape = sorted({r["county_fips"] for r in rows} - {f["properties"]["county_fips"] for f in gj["features"]})
    geojson.parent.mkdir(parents=True, exist_ok=True)
    geojson.write_text(json.dumps(gj, separators=(",", ":")))
    return {"counties": len(rows), "shapes": len(gj["features"]), "no_shape": no_shape,
            "geojson_mb": geojson.stat().st_size / 1e6, "csv_mb": county_csv.stat().st_size / 1e6}


def main() -> None:
    cfg = config()
    url = cfg["geo"]["county_shapes_url"]
    shapes = RAW_GEO / url.rsplit("/", 1)[-1]
    if not shapes.exists():
        raise SystemExit(f"{shapes.name} is missing; run `make ookla-county` first")
    s = export(PROCESSED / "county_score_v1.parquet", shapes, cfg)
    print(f"Wrote {s['counties']} counties to {COUNTY_CSV.relative_to(ROOT)} ({s['csv_mb']:.1f} MB)")
    print(f"Wrote {s['shapes']} outlines to {GEOJSON.relative_to(ROOT)} ({s['geojson_mb']:.1f} MB)")
    if s["no_shape"]:
        print(f"WARNING: {len(s['no_shape'])} counties have no outline on the map: {s['no_shape'][:10]}")


if __name__ == "__main__":
    main()
