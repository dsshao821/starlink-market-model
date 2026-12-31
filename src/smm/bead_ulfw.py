"""Check: what if the BEAD share used BEAD's own definition of service?

The BEAD share behind the window-closing flag is terrestrial BEAD awards at homes this FCC map lists without
terrestrial 100/20, over all such homes. "Terrestrial" here includes unlicensed fixed wireless (FCC code 70)
and "other" (code 0). The BEAD NOFO doesn't count either as Reliable Broadband Service, so a home served only
by them is unserved for BEAD (the June 2025 restructuring notice let unlicensed providers ask states to drop
homes they could show they serve).

This prints both versions side by side for each capacity state, without changing any build output:

- model:  served = any terrestrial 100/20 (what the site uses now)
- BEAD:   served = 100/20 from fiber, cable, DSL or licensed / licensed-by-rule fixed wireless only

Needs data/processed/locations_<st>.parquet with the served_100_20_reliable column (rerun
`make fcc-locations` if it's missing) and data/processed/bead_locations.parquet (`make bead`).

    python -m smm.bead_ulfw
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import h3

from smm.paths import PROCESSED, ROOT, config

SPOKANE = "53063"


def load(con: duckdb.DuckDBPyConnection, location_files: dict[str, Path], bead_file: Path) -> list[str]:
    """Load the states that have the served_100_20_reliable column. Returns the states skipped, with why."""
    skipped, ready = [], {}
    for st, p in location_files.items():
        if not p.exists():
            skipped.append(f"{st}: {p.name} is missing (run `python -m smm.locations --state {st}`)")
            continue
        cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{p}')").fetchall()}
        if "served_100_20_reliable" not in cols:
            skipped.append(f"{st}: {p.name} predates the served_100_20_reliable column "
                           f"(rerun `python -m smm.locations --state {st}`)")
            continue
        ready[st] = p
    if not ready:
        raise SystemExit("No state is ready:\n  " + "\n  ".join(skipped))
    location_files = ready
    if not bead_file.exists():
        raise SystemExit(f"{bead_file} is missing: run `make bead`")
    unions = " UNION ALL ".join(
        f"SELECT '{st}' AS state, location_id, h3_res8, county_fips, residential, served_100_20, "
        f"served_100_20_reliable FROM read_parquet('{p}')" for st, p in location_files.items())
    con.execute(f"CREATE OR REPLACE TABLE loc AS {unions}")
    # smm.capacity drops homes whose FCC hex id isn't a valid H3 cell, so drop them here too
    cells = [r[0] for r in con.execute("SELECT DISTINCT h3_res8 FROM loc WHERE h3_res8 IS NOT NULL").fetchall()]
    bad = [c for c in cells if not h3.is_valid_cell(c)]
    if bad:
        con.execute("DELETE FROM loc WHERE list_contains($bad, h3_res8)", {"bad": bad})
    con.execute(f"CREATE OR REPLACE TABLE bead AS SELECT state, location_id, terrestrial FROM read_parquet('{bead_file}')")
    return skipped


def county_compare(con: duckdb.DuckDBPyConnection, min_share: float) -> list[dict]:
    """One row per county: the BEAD share and window-closing flag under both definitions.

    Same home filter as smm.capacity (residential, with a hex and a county). Each location is matched to at
    most one award row, as in smm.capacity."""
    rows = con.execute("""
        SELECT l.state, l.county_fips,
               count(*) FILTER (WHERE NOT l.served_100_20)                                   AS unserved_model,
               count(b.location_id) FILTER (WHERE b.terrestrial AND NOT l.served_100_20)      AS awards_model,
               count(*) FILTER (WHERE NOT l.served_100_20_reliable)                          AS unserved_bead,
               count(b.location_id) FILTER (WHERE b.terrestrial AND NOT l.served_100_20_reliable) AS awards_bead,
               count(*) FILTER (WHERE l.served_100_20 AND NOT l.served_100_20_reliable)      AS ulfw_only,
               count(b.location_id) FILTER (WHERE b.terrestrial AND l.served_100_20
                                            AND NOT l.served_100_20_reliable)                 AS awards_ulfw_only
        FROM loc l
        LEFT JOIN bead b ON b.state = l.state AND b.location_id = l.location_id
        WHERE l.residential AND l.h3_res8 IS NOT NULL AND l.county_fips IS NOT NULL
        GROUP BY 1, 2 ORDER BY 1, 2
    """).fetchall()
    out = []
    for st, fips, um, am, ub, ab, uo, ao in rows:
        sm = am / um if um else None
        sb = ab / ub if ub else None
        for share in (sm, sb):
            if share is not None and not 0 <= share <= 1:
                raise ValueError(f"{fips}: BEAD share {share:.3f} outside 0 to 1")
        out.append({"state": st, "county_fips": fips, "unserved_model": um, "awards_model": am, "share_model": sm,
                    "window_model": sm is not None and sm >= min_share, "unserved_bead": ub, "awards_bead": ab,
                    "share_bead": sb, "window_bead": sb is not None and sb >= min_share,
                    "ulfw_only": uo, "awards_ulfw_only": ao})
    return out


def county_names(root: Path = ROOT) -> dict[str, str]:
    f = root / "site" / "sources" / "counties" / "county_score.csv"
    if not f.exists():
        return {}
    return dict(duckdb.sql(f"SELECT county_fips, county_name FROM read_csv('{f}', all_varchar = true)").fetchall())


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def report(rows: list[dict], names: dict[str, str], min_share: float) -> str:
    lines = [f"BEAD share under two definitions of service (window closing at {min_share:.0%} or more)", ""]
    for st in sorted({r["state"] for r in rows}):
        rs = [r for r in rows if r["state"] == st]
        tot = {k: sum(r[k] for r in rs) for k in ("unserved_model", "awards_model", "unserved_bead", "awards_bead",
                                                  "ulfw_only", "awards_ulfw_only")}
        wm = sum(r["window_model"] for r in rs)
        wb = sum(r["window_bead"] for r in rs)
        lines.append(f"{st}: {len(rs)} counties")
        lines.append(f"  homes served only by unlicensed fixed wireless or 'other' at 100/20: {tot['ulfw_only']:,}; "
                     f"terrestrial BEAD awards at them: {tot['awards_ulfw_only']:,}")
        lines.append(f"  model: {tot['awards_model']:,} of {tot['unserved_model']:,} unserved homes have a terrestrial "
                     f"award ({pct(tot['awards_model'] / tot['unserved_model'] if tot['unserved_model'] else None)}); "
                     f"window closing in {wm} counties")
        lines.append(f"  BEAD:  {tot['awards_bead']:,} of {tot['unserved_bead']:,} "
                     f"({pct(tot['awards_bead'] / tot['unserved_bead'] if tot['unserved_bead'] else None)}); "
                     f"window closing in {wb} counties")
        on = [r for r in rs if r["window_bead"] and not r["window_model"]]
        off = [r for r in rs if r["window_model"] and not r["window_bead"]]
        for label, group in (("turns on", on), ("turns off", off)):
            if group:
                lines.append(f"  window closing {label} in {len(group)}:")
                for r in group:
                    lines.append(f"    {r['county_fips']} {names.get(r['county_fips'], '')}: "
                                 f"{pct(r['share_model'])} -> {pct(r['share_bead'])}")
        moved = sorted(rs, key=lambda r: -abs((r["share_bead"] or 0) - (r["share_model"] or 0)))[:5]
        lines.append("  largest moves:")
        for r in moved:
            lines.append(f"    {r['county_fips']} {names.get(r['county_fips'], '')}: {pct(r['share_model'])} -> "
                         f"{pct(r['share_bead'])} (unlicensed-only homes {r['ulfw_only']:,})")
        lines.append("")
    sp = next((r for r in rows if r["county_fips"] == SPOKANE), None)
    if sp:
        lines.append(f"Spokane: model {sp['awards_model']:,} / {sp['unserved_model']:,} = {pct(sp['share_model'])}; "
                     f"BEAD {sp['awards_bead']:,} / {sp['unserved_bead']:,} = {pct(sp['share_bead'])}")
    lines.append(f"Window closing, all states: model {sum(r['window_model'] for r in rows)}, "
                 f"BEAD {sum(r['window_bead'] for r in rows)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    cfg = config()
    states = [s.upper() for s in cfg["capacity"]["states"]]
    min_share = float(cfg["bead"]["window_closing_min_share"])
    con = duckdb.connect()
    skipped = load(con, {st: PROCESSED / f"locations_{st.lower()}.parquet" for st in states},
                   PROCESSED / "bead_locations.parquet")
    print(report(county_compare(con, min_share), county_names(), min_share))
    for line in skipped:
        print(f"Skipped {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
