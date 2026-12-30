"""Weekend 7: the capacity check on Starlink-cell-sized hexes, for the states in capacity.states.

Needs `make fcc-locations` (smm.locations), `make bead` (smm.bead), `make score` and the newest
CelesTrak shell counts (`make celestrak-latest`). Writes:

- data/processed/hex_capacity.parquet     one row per (hex, county): residential homes, unserved (no
                                          terrestrial 100/20) and served homes, Starlink-listed homes,
                                          BEAD award counts (terrestrial ones also counted at unserved
                                          homes alone), and the hex's latitude, latitude factor and
                                          area scale
- data/processed/county_capacity.parquet  one row per county in those states: unserved homes, the share
                                          in hexes over the ceiling, hex counts, BEAD counts, the
                                          window-closing flag, the v1 tier and the tier with Hold
- data/processed/capacity_meta.json       what the build used (FCC as-of, CelesTrak snapshot, shells)

Hexes are H3 cells at capacity.h3_resolution (5 by default, about 253 km2), made from the FCC's
resolution-8 hex on each location. The Hold rule itself is in smm.hold, shared with the MCP server.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import h3

from smm import hold, latitude
from smm.paths import PROCESSED, ROOT, config

HEX_PARQUET = PROCESSED / "hex_capacity.parquet"
COUNTY_PARQUET = PROCESSED / "county_capacity.parquet"
META_JSON = PROCESSED / "capacity_meta.json"


def area_scale(resolution: int) -> float:
    """Hex area relative to a resolution-5 hex: the ceiling is per res-5 cell."""
    return h3.average_hexagon_area(resolution, "km^2") / h3.average_hexagon_area(5, "km^2")


def latitude_inputs(cfg: dict, root: Path = ROOT) -> tuple[list[tuple[float, float]], str, float]:
    lat_cfg = cfg["capacity"]["latitude"]
    shells, snapshot = latitude.read_shells(root / lat_cfg["shells_file"],
                                            float(cfg["celestrak"]["operating_altitude_min_km"]))
    window = latitude.footprint_deg(float(lat_cfg["altitude_km"]), float(lat_cfg["min_elevation_deg"]))
    return shells, snapshot, window


def build_parts(con: duckdb.DuckDBPyConnection, location_files: dict[str, Path], bead_file: Path | None,
                cfg: dict, shells: list[tuple[float, float]], window: float) -> dict:
    """Create table hex_parts in con. Returns counts for the report."""
    cap = cfg["capacity"]
    res = int(cap["h3_resolution"])
    unions = " UNION ALL ".join(
        f"SELECT '{st}' AS state, * FROM read_parquet('{p}')" for st, p in location_files.items())
    con.execute(f"CREATE OR REPLACE TABLE loc AS {unions}")
    if bead_file is not None:
        con.execute(f"CREATE OR REPLACE TABLE bead AS SELECT * FROM read_parquet('{bead_file}')")
    else:
        con.execute("CREATE OR REPLACE TABLE bead (state VARCHAR, location_id VARCHAR, terrestrial BOOLEAN, "
                    "fiber BOOLEAN, spacex BOOLEAN, amazon_leo BOOLEAN)")
    # FCC res-8 hex -> the capacity resolution
    cells = [r[0] for r in con.execute("SELECT DISTINCT h3_res8 FROM loc WHERE h3_res8 IS NOT NULL").fetchall()]
    parents = [h3.cell_to_parent(c, res) if h3.is_valid_cell(c) else None for c in cells]
    bad = sum(1 for p in parents if p is None)
    con.execute("CREATE OR REPLACE TABLE res8_map AS SELECT unnest($a) AS h3_res8, unnest($b) AS h3",
                {"a": cells, "b": parents})
    con.execute("""
        CREATE OR REPLACE TABLE parts_raw AS
        SELECT l.state, m.h3, l.county_fips,
               count(*)                                                         AS residential,
               count(*) FILTER (WHERE NOT l.served_100_20)                      AS unserved,
               count(*) FILTER (WHERE l.served_100_20)                          AS served,
               count(*) FILTER (WHERE l.starlink_listed)                        AS starlink_listed,
               count(b.location_id) FILTER (WHERE b.terrestrial)                AS bead_terrestrial,
               -- BEAD eligibility was set on earlier FCC maps and by default didn't count unlicensed fixed wireless,
               -- so some awarded homes have terrestrial 100/20 here. Only awards at homes this map calls unserved
               -- count toward window closing.
               count(b.location_id) FILTER (WHERE b.terrestrial AND NOT l.served_100_20) AS bead_terrestrial_unserved,
               count(b.location_id) FILTER (WHERE b.fiber)                      AS bead_fiber,
               count(b.location_id) FILTER (WHERE b.spacex)                     AS bead_spacex,
               count(b.location_id) FILTER (WHERE b.amazon_leo)                 AS bead_amazon_leo
        FROM loc l
        JOIN res8_map m USING (h3_res8)
        LEFT JOIN bead b ON b.state = l.state AND b.location_id = l.location_id
        WHERE l.residential AND m.h3 IS NOT NULL AND l.county_fips IS NOT NULL
        GROUP BY ALL
    """)
    hex_ids = [r[0] for r in con.execute("SELECT DISTINCT h3 FROM parts_raw").fetchall()]
    ref = float(cap["ceiling_reference_latitude"])
    lats, lons, factors = [], [], []
    for c in hex_ids:
        lat, lon = h3.cell_to_latlng(c)
        lats.append(round(lat, 4))
        lons.append(round(lon, 4))
        factors.append(round(latitude.factor(lat, ref, shells, window), 4))
    con.execute("CREATE OR REPLACE TABLE hex_geo AS SELECT unnest($h) AS h3, unnest($lat) AS lat, "
                "unnest($lon) AS lon, unnest($f) AS lat_factor",
                {"h": hex_ids, "lat": lats, "lon": lons, "f": factors})
    con.execute("CREATE OR REPLACE TABLE hex_parts AS SELECT p.*, g.lat, g.lon, g.lat_factor, "
                "$scale AS area_scale FROM parts_raw p JOIN hex_geo g USING (h3) ORDER BY h3, county_fips",
                {"scale": round(area_scale(res), 6)})
    matched = con.execute("""
        SELECT b.state, count(*) AS awards, count(l.location_id) AS matched,
               count(l.location_id) FILTER (WHERE l.residential) AS residential,
               count(*) FILTER (WHERE b.spacex) AS spacex, count(l.location_id) FILTER (WHERE b.spacex) AS spacex_matched,
               count(l.location_id) FILTER (WHERE b.terrestrial AND l.residential) AS terrestrial_matched,
               count(l.location_id) FILTER (WHERE b.terrestrial AND l.residential AND l.served_100_20)
                   AS terrestrial_at_served
        FROM bead b LEFT JOIN loc l ON l.state = b.state AND l.location_id = b.location_id
        GROUP BY 1 ORDER BY 1""").fetchall()
    return {"bad_res8": bad, "hexes": len(hex_ids),
            "bead": {r[0]: {"awards": r[1], "matched": r[2], "matched_residential": r[3],
                            "spacex": r[4], "spacex_matched": r[5], "terrestrial_matched": r[6],
                            "terrestrial_at_served": r[7]} for r in matched}}


def county_capacity(con: duckdb.DuckDBPyConnection, score_file: Path, cfg: dict) -> list[dict]:
    """Per county in the capacity states: hold share, BEAD counts, window closing, tier with Hold.

    bead_terrestrial_share is terrestrial awards at homes this FCC map lists without terrestrial 100/20, over
    all such homes, so it can't pass 100%. bead_terrestrial counts every terrestrial award, including ones at
    homes counted as served here (BEAD eligibility used earlier maps and by default didn't count unlicensed fixed
    wireless)."""
    p = hold.Params.from_config(cfg["capacity"]).check()
    by_county = hold.counties(con, "hex_parts", p)
    tiers = dict(con.execute(f"SELECT county_fips, tier FROM read_parquet('{score_file}')").fetchall())
    bead = {r[0]: r[1:] for r in con.execute(
        "SELECT county_fips, sum(bead_terrestrial), sum(bead_fiber), sum(bead_spacex), sum(bead_amazon_leo), "
        "sum(served), sum(starlink_listed), sum(bead_terrestrial_unserved) FROM hex_parts GROUP BY 1").fetchall()}
    min_window = float(cfg["bead"]["window_closing_min_share"])
    out = []
    for fips, c in by_county.items():
        terr, fiber, spacex, leo, served, star, terr_unserved = (int(v) for v in bead[fips])
        unserved = int(c["unserved"])
        share = terr_unserved / unserved if unserved else None
        if share is not None and not 0 <= share <= 1:
            raise ValueError(f"{fips}: BEAD share of unserved homes is {share:.3f}, outside 0 to 1")
        row = {
            "county_fips": fips, "state": c["state"], "residential_locations": int(c["residential"]),
            "unserved_locations": unserved, "served_share_locations": served / c["residential"] if c["residential"] else None,
            "starlink_listed_share": star / c["residential"] if c["residential"] else None,
            "unserved_in_hold": int(c["unserved_in_hold"]), "hold_share": c["hold_share"],
            "hexes": int(c["hexes"]), "hold_hexes": int(c["hold_hexes"]),
            "bead_terrestrial": terr, "bead_fiber": fiber, "bead_spacex": spacex, "bead_amazon_leo": leo,
            "bead_terrestrial_unserved": terr_unserved, "bead_terrestrial_share": share, "window_closing": bool(share is not None and share >= min_window),
            "tier_v1": tiers.get(fips),
        }
        row["tier"] = hold.tier(row["tier_v1"], row["hold_share"], p)
        out.append(row)
    return out


def write_rows(con: duckdb.DuckDBPyConnection, rows: list[dict], path: Path) -> None:
    cols = list(rows[0])
    con.execute("CREATE OR REPLACE TABLE _out AS SELECT " + ", ".join(
        f"unnest($c{i}) AS {c}" for i, c in enumerate(cols)), {f"c{i}": [r[c] for r in rows] for i, c in enumerate(cols)})
    con.execute(f"COPY _out TO '{path}' (FORMAT parquet)")


def main() -> int:
    cfg = config()
    states = [s.upper() for s in cfg["capacity"]["states"]]
    files = {st: PROCESSED / f"locations_{st.lower()}.parquet" for st in states}
    missing = [str(p.name) for p in files.values() if not p.exists()]
    if missing:
        raise SystemExit(f"Missing {missing}: run `make fcc-locations` first")
    score = PROCESSED / "county_score_v1.parquet"
    if not score.exists():
        raise SystemExit(f"{score.name} is missing: run `make score` first")
    bead_file = PROCESSED / "bead_locations.parquet"
    if not bead_file.exists():
        print("WARNING: no BEAD awards (run `make bead`); window closing and the BEAD validation will be empty")
        bead_file = None
    shells, snapshot, window = latitude_inputs(cfg)
    con = duckdb.connect()
    s = build_parts(con, files, bead_file, cfg, shells, window)
    con.execute(f"COPY hex_parts TO '{HEX_PARQUET}' (FORMAT parquet)")
    rows = county_capacity(con, score, cfg)
    write_rows(con, rows, COUNTY_PARQUET)
    meta = {"states": states, "h3_resolution": int(cfg["capacity"]["h3_resolution"]),
            "fcc_as_of": str(cfg["fcc"].get("as_of") or ""), "celestrak_snapshot": snapshot,
            "shells": [{"inclination": round(i, 2), "satellites": int(n)} for i, n in shells],
            "footprint_deg": round(window, 2), "bead": s["bead"], "hexes": s["hexes"]}
    META_JSON.write_text(json.dumps(meta, indent=2))
    p = hold.Params.from_config(cfg["capacity"])
    print(f"CelesTrak snapshot {snapshot}: " + ", ".join(f"{m['satellites']:,} at {m['inclination']}°" for m in meta["shells"]))
    print(f"Assumptions: ceiling {p.ceiling_subscribers_per_cell:g} subscribers per res-5 cell at "
          f"{cfg['capacity']['ceiling_reference_latitude']}°, take rate {p.take_rate_unserved:.0%} unserved / "
          f"{p.take_rate_served:.0%} served, Hold at {p.hold_min_share:.0%} of a county's unserved homes")
    for st in states:
        in_state = [h for h in hold.hexes(con, "hex_parts", p) if h["state"] == st]
        over = sum(1 for h in in_state if h["over_ceiling"])
        cs = [r for r in rows if r["state"] == st]
        held = [r for r in cs if r["tier"] == "Hold"]
        closing = sum(1 for r in cs if r["window_closing"])
        b = s["bead"].get(st)
        print(f"{st}: {len(in_state)} hexes, {over} over the ceiling; {len(held)} of {len(cs)} counties Hold; "
              f"{closing} window closing")
        if b:
            print(f"  BEAD: {b['matched']:,} of {b['awards']:,} award locations found in the FCC files "
                  f"({b['spacex_matched']:,} of {b['spacex']:,} Starlink awards)")
            if b.get("terrestrial_matched"):
                print(f"  BEAD: {b['terrestrial_at_served']:,} of {b['terrestrial_matched']:,} terrestrial award homes "
                      f"already have terrestrial 100/20 on this FCC map; window closing counts only the rest")
    if s["bad_res8"]:
        print(f"WARNING: {s['bad_res8']} FCC hex ids weren't valid H3 cells and were skipped")
    print(f"Wrote {HEX_PARQUET.name}, {COUNTY_PARQUET.name} and {META_JSON.name}. Next: `make capacity-check`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
