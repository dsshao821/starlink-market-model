"""Weekend 7: checks on the capacity model. Run after `make capacity`; paste the output back.

1. Location files vs county summaries: the share of homes with terrestrial 100/20 from the location
   files should match the county summary files the v1 score uses. A gap means the two FCC downloads
   don't line up (different release, or the low-latency rule; see capacity.require_low_latency).
2. Hold by state: hexes over the ceiling, counties that become Hold, and the subscribers the
   assumptions imply.
3. Compared with Starlink's prices: the share of Starlink's BEAD award locations that fall in hexes
   over the ceiling, next to the share Hasan (arXiv 2611.34050) found Max-only or surcharged in
   December 2026, and next to the share of all unserved homes in those hexes (the base rate).
4. Sensitivity: the same at other ceilings and take rates, because both are assumptions.
5. Where: the share of unserved homes in hexes over the ceiling by latitude band, and the hexes
   furthest over.

What 3 can and can't show is in the README (Capacity model > Validation).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

from smm import hold
from smm.capacity import COUNTY_PARQUET, HEX_PARQUET, META_JSON
from smm.paths import PROCESSED, config


def load(con: duckdb.DuckDBPyConnection, hex_parquet: Path, county_parquet: Path, score_parquet: Path) -> None:
    con.execute(f"CREATE OR REPLACE TABLE hex_parts AS SELECT * FROM read_parquet('{hex_parquet}')")
    con.execute(f"CREATE OR REPLACE TABLE cap AS SELECT * FROM read_parquet('{county_parquet}')")
    con.execute(f"CREATE OR REPLACE TABLE score AS SELECT * FROM read_parquet('{score_parquet}')")


def summary_vs_locations(con: duckdb.DuckDBPyConnection) -> list[dict]:
    rel = con.execute("""
        SELECT c.state, c.county_fips, s.county_name, c.served_share_locations AS from_locations,
               s.share_terrestrial_100_20 AS from_summary,
               c.served_share_locations - s.share_terrestrial_100_20 AS diff
        FROM cap c JOIN score s USING (county_fips)
        WHERE s.share_terrestrial_100_20 IS NOT NULL ORDER BY abs(diff) DESC""")
    cols = [d[0] for d in rel.description]
    return [dict(zip(cols, r)) for r in rel.fetchall()]


def bead_in_hold(con: duckdb.DuckDBPyConnection, p: hold.Params) -> dict[str, dict]:
    """Per state: Starlink BEAD awards and all unserved homes, and the shares in hexes over the ceiling."""
    con.execute("CREATE OR REPLACE TEMP TABLE hx AS " + hold.hex_sql("hex_parts"),
                {"ceiling": p.ceiling_subscribers_per_cell, "take_u": p.take_rate_unserved,
                 "take_s": p.take_rate_served})
    rows = con.execute("""
        SELECT p.state, sum(p.bead_spacex), sum(p.bead_spacex) FILTER (WHERE hx.over_ceiling),
               sum(p.unserved), sum(p.unserved) FILTER (WHERE hx.over_ceiling),
               count(DISTINCT p.h3), count(DISTINCT p.h3) FILTER (WHERE hx.over_ceiling)
        FROM hex_parts p JOIN hx USING (h3) GROUP BY 1 ORDER BY 1""").fetchall()
    out = {}
    for st, spacex, spacex_hold, unserved, unserved_hold, hexes, hold_hexes in rows:
        out[st] = {"spacex_awards": int(spacex or 0), "spacex_in_hold": int(spacex_hold or 0),
                   "spacex_share": (spacex_hold or 0) / spacex if spacex else None,
                   "unserved": int(unserved or 0), "unserved_share": (unserved_hold or 0) / unserved if unserved else None,
                   "hexes": hexes, "hold_hexes": hold_hexes}
    demand = dict(con.execute("SELECT state, sum(demand) FROM hx GROUP BY 1").fetchall())
    for st in out:
        out[st]["implied_subscribers"] = demand.get(st)
    return out


def hold_counties(con: duckdb.DuckDBPyConnection, p: hold.Params) -> dict[str, int]:
    tiers = dict(con.execute("SELECT county_fips, tier FROM score").fetchall())
    out: dict[str, int] = {}
    for fips, c in hold.counties(con, "hex_parts", p).items():
        if hold.tier(tiers.get(fips), c["hold_share"], p) == "Hold":
            out[c["state"]] = out.get(c["state"], 0) + 1
    return out


def by_latitude(con: duckdb.DuckDBPyConnection, p: hold.Params) -> list[tuple]:
    con.execute("CREATE OR REPLACE TEMP TABLE hx AS " + hold.hex_sql("hex_parts"),
                {"ceiling": p.ceiling_subscribers_per_cell, "take_u": p.take_rate_unserved,
                 "take_s": p.take_rate_served})
    return con.execute("""
        SELECT state, floor(lat) AS band, sum(unserved), sum(unserved) FILTER (WHERE over_ceiling),
               count(*), count(*) FILTER (WHERE over_ceiling)
        FROM hx GROUP BY 1, 2 ORDER BY 1, 2 DESC""").fetchall()


def furthest_over(con: duckdb.DuckDBPyConnection, p: hold.Params, n: int = 10) -> list[tuple]:
    con.execute("CREATE OR REPLACE TEMP TABLE hx AS " + hold.hex_sql("hex_parts"),
                {"ceiling": p.ceiling_subscribers_per_cell, "take_u": p.take_rate_unserved,
                 "take_s": p.take_rate_served})
    return con.execute("""
        WITH main AS (SELECT h3, arg_max(county_fips, residential) AS county_fips FROM hex_parts GROUP BY 1)
        SELECT hx.state, hx.h3, s.county_name, round(hx.demand), round(hx.ceiling), round(hx.demand / hx.ceiling, 2),
               hx.unserved, hx.served
        FROM hx JOIN main USING (h3) LEFT JOIN score s USING (county_fips)
        WHERE hx.over_ceiling ORDER BY hx.demand / hx.ceiling DESC LIMIT ?""", [n]).fetchall()


def pct(v) -> str:
    return "n/a" if v is None else f"{v:.1%}"


def main() -> int:
    cfg = config()
    for f in (HEX_PARQUET, COUNTY_PARQUET):
        if not f.exists():
            raise SystemExit(f"{f.name} is missing: run `make capacity` first")
    con = duckdb.connect()
    load(con, HEX_PARQUET, COUNTY_PARQUET, PROCESSED / "county_score_v1.parquet")
    meta = json.loads(META_JSON.read_text()) if META_JSON.exists() else {}
    p = hold.Params.from_config(cfg["capacity"]).check()

    print("== 1. Location files vs county summaries (share of homes with terrestrial 100/20) ==")
    rows = summary_vs_locations(con)
    if rows:
        diffs = sorted(abs(r["diff"]) for r in rows)
        print(f"{len(rows)} counties. Median gap {diffs[len(diffs) // 2]:.3f}, largest {diffs[-1]:.3f}.")
        for r in rows[:5]:
            print(f"  {r['county_fips']} {r['county_name']}: locations {r['from_locations']:.3f}, "
                  f"summary {r['from_summary']:.3f}")
        if diffs[len(diffs) // 2] > 0.03:
            other = "false" if cfg["capacity"]["require_low_latency"] else "true"
            print(f"  The median gap is over 0.03: try capacity.require_low_latency: {other}, or check that both "
                  "downloads have the same as-of date.")

    print("\n== 2. Hold by state ==")
    print(f"Assumptions: ceiling {p.ceiling_subscribers_per_cell:g} subscribers per res-5 cell at "
          f"{cfg['capacity']['ceiling_reference_latitude']} deg, take rate {p.take_rate_unserved:.0%} of unserved and "
          f"{p.take_rate_served:.0%} of served homes, county Hold at {p.hold_min_share:.0%} of its unserved homes.")
    if meta:
        print(f"CelesTrak snapshot {meta.get('celestrak_snapshot')}, H3 resolution {meta.get('h3_resolution')}.")
    base = bead_in_hold(con, p)
    held = hold_counties(con, p)
    for st, b in base.items():
        names = [r[0] for r in con.execute(
            "SELECT s.county_name || ' (' || c.tier_v1 || ', ' || round(c.hold_share * 100) || '%)' FROM cap c "
            "JOIN score s USING (county_fips) WHERE c.state = ? AND c.tier = 'Hold' ORDER BY c.hold_share DESC",
            [st]).fetchall()]
        print(f"{st}: {b['hold_hexes']} of {b['hexes']} hexes over the ceiling, holding {pct(b['unserved_share'])} of "
              f"unserved homes. Implied Starlink subscribers: {b['implied_subscribers']:,.0f}. "
              f"{held.get(st, 0)} counties Hold: {', '.join(names) or 'none'}")
        closing = con.execute("SELECT count(*), sum(bead_terrestrial), sum(bead_fiber) FROM cap WHERE state = ? "
                              "AND window_closing", [st]).fetchone()
        print(f"  Window closing: {closing[0]} counties (terrestrial BEAD awards for at least "
              f"{cfg['bead']['window_closing_min_share']:.0%} of their unserved homes)")

    print("\n== 3. Compared with Starlink's December prices (Hasan, arXiv 2611.34050) ==")
    ref = cfg["validation"]["bead_spacex_constrained_dec_2026"]
    for st, b in base.items():
        r = ref.get(st, {})
        bead_meta = meta.get("bead", {}).get(st, {})
        print(f"{st}: Starlink BEAD award locations in hexes over the ceiling: {pct(b['spacex_share'])} "
              f"({b['spacex_in_hold']:,} of {b['spacex_awards']:,} found in the FCC files"
              + (f"; {bead_meta.get('spacex', 0):,} in the award list" if bead_meta else "") + ").")
        if r:
            print(f"  Paper, December: Max-only or surcharge {pct(r.get('max_only_or_surcharge'))}, any constraint "
                  f"{pct(r.get('constrained'))} of {r.get('locations', 0):,} locations.")
        else:
            print(f"  Paper: no figures for {st}. Its state table lists the ten states with the most constrained "
                  f"Starlink BEAD locations; {st} is in the 'other states' row, so it has fewer than the tenth.")
        print(f"  Base rate: {pct(b['unserved_share'])} of all unserved homes are in hexes over the ceiling.")

    print("\n== 4. Sensitivity: Starlink BEAD awards in hexes over the ceiling, and Hold counties ==")
    states = list(base)
    print("ceiling  take(unserved)  " + "  ".join(f"{st} awards  {st} counties" for st in states))
    for mult in (0.5, 1, 2, 4):
        for take in (0.1, 0.2, 0.3):
            q = p.with_(ceiling_subscribers_per_cell=p.ceiling_subscribers_per_cell * mult, take_rate_unserved=take)
            b, h = bead_in_hold(con, q), hold_counties(con, q)
            cells = "  ".join(f"{pct(b[st]['spacex_share']):>9}  {h.get(st, 0):>11}" for st in states)
            print(f"{q.ceiling_subscribers_per_cell:>7g}  {take:>14.0%}  {cells}")

    print("\n== 5. Where: unserved homes in hexes over the ceiling, by latitude ==")
    for st, band, unserved, over, hexes, hexes_over in by_latitude(con, p):
        print(f"  {st} {int(band)}-{int(band) + 1} N: {pct((over or 0) / unserved if unserved else None)} of "
              f"{int(unserved or 0):,} unserved homes ({hexes_over} of {hexes} hexes)")
    print("Hexes furthest over the ceiling:")
    for st, h3id, name, demand, ceiling, ratio, unserved, served in furthest_over(con, p):
        print(f"  {st} {h3id} {name}: demand {demand:,.0f} vs ceiling {ceiling:,.0f} ({ratio}x); "
              f"{unserved:,} unserved, {served:,} served homes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
