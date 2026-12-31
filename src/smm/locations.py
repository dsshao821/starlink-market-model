"""Weekend 7: FCC location-level availability for the capacity states -> one row per location.

Reads the FCC's "Fixed Broadband Availability Data" files, which you download by hand (see
data/raw/fcc/README.md): one ZIP per state and technology, each holding a CSV with one row per
provider per location. Put them in data/raw/fcc/locations/<ST>/ (zipped or unzipped).

Writes data/processed/locations_<st>.parquet, one row per location:

- location_id, h3_res8 (the FCC's resolution-8 hex), county_fips (from the census block)
- residential      some provider reports residential service there (R or X)
- served_100_20    a terrestrial provider (not satellite) offers residential 100/20 Mbps,
                   with low latency when capacity.require_low_latency is true
- served_100_20_reliable  the same, counting only BEAD's "reliable" technologies: fiber, cable, DSL and
                   fixed wireless on licensed or licensed-by-rule spectrum (codes 10, 40, 50, 71, 72). Unlicensed
                   fixed wireless (70) and "other" (0) don't count, as in the BEAD NOFO. Only smm.bead_ulfw reads it.
- starlink_listed  Starlink (technology 61) lists it

Location ids come from the FCC's Location Fabric (licensed through CostQuest). They stay on your
machine: only hex totals are ever exported.

    python -m smm.locations            # every state in capacity.states
    python -m smm.locations --state WA
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import zipfile
from pathlib import Path

import duckdb

from smm.paths import PROCESSED, RAW_FCC, config

LOCATIONS_DIR = RAW_FCC / "locations"
REQUIRED = ["provider_id", "brand_name", "location_id", "technology", "max_advertised_download_speed",
            "max_advertised_upload_speed", "low_latency", "business_residential_code", "state_usps",
            "block_geoid", "h3_res8_id"]
TERRESTRIAL = (0, 10, 40, 50, 70, 71, 72)
# BEAD NOFO "Reliable Broadband Service": fiber, cable, DSL, fixed wireless on licensed or hybrid spectrum.
# The FCC files a licensed/unlicensed hybrid under 71 and a licensed-by-rule hybrid under 72.
BEAD_RELIABLE = (10, 40, 50, 71, 72)
NGSO = 61
# bdc_53_Cable_fixed_broadband_J26_10dec2026.csv -> J26 (June 30, 2026)
AS_OF = re.compile(r"_fixed_broadband_([JD])(\d{2})_", re.I)


def tech_from_name(name: str) -> str:
    """bdc_53_Cable_fixed_broadband_J26_10dec2026.csv -> 'Cable'."""
    m = re.match(r"bdc_\d+_(.+?)_fixed_broadband", name, re.I)
    return m.group(1) if m else name


def as_of_from_name(name: str) -> dt.date | None:
    m = AS_OF.search(name)
    if not m:
        return None
    year = 2000 + int(m.group(2))
    return dt.date(year, 6, 30) if m.group(1).upper() == "J" else dt.date(year, 12, 31)


def state_files(state: str, root: Path = LOCATIONS_DIR) -> list[Path]:
    """The state's CSVs, unzipping any ZIP that has no CSV next to it yet."""
    folder = root / state.upper()
    if not folder.is_dir():
        raise SystemExit(f"{folder} is missing. Download the FCC location files: see data/raw/fcc/README.md")
    for z in sorted(folder.glob("*.zip")):
        with zipfile.ZipFile(z) as zf:
            for member in zf.namelist():
                if member.lower().endswith(".csv") and not (folder / Path(member).name).exists():
                    print(f"Unzipping {z.name}")
                    with zf.open(member) as src, open(folder / Path(member).name, "wb") as dst:
                        while chunk := src.read(1 << 22):
                            dst.write(chunk)
    files = sorted(folder.glob("*.csv"))
    if not files:
        raise SystemExit(f"No CSV or ZIP files in {folder}. See data/raw/fcc/README.md")
    return files


def check_as_of(files: list[Path], expected: str | None) -> dt.date | None:
    dates = {as_of_from_name(f.name) for f in files} - {None}
    if len(dates) > 1:
        raise SystemExit(f"The files mix FCC releases {sorted(map(str, dates))}. Keep one as-of date per state.")
    got = next(iter(dates), None)
    if got and expected and str(got) != str(expected):
        raise SystemExit(f"The location files are as of {got}, but fcc.as_of in config/weights.yaml is {expected}. "
                         "Use the same release as the county summaries, or rebuild those too.")
    return got


def location_sql(files: list[Path], state: str, require_low_latency: bool) -> str:
    paths = ", ".join("'" + str(f).replace("'", "''") + "'" for f in files)
    latency = "AND low_latency = '1'" if require_low_latency else ""
    terr = ", ".join(str(c) for c in TERRESTRIAL)
    reliable = ", ".join(str(c) for c in BEAD_RELIABLE)
    return f"""
        WITH rows AS (
            SELECT *, TRY_CAST(technology AS INTEGER) AS tech,
                   TRY_CAST(max_advertised_download_speed AS DOUBLE) AS down,
                   TRY_CAST(max_advertised_upload_speed AS DOUBLE) AS up,
                   business_residential_code IN ('R', 'X') AS res
            FROM read_csv([{paths}], all_varchar = true, union_by_name = true, header = true,
                          quote = '"', escape = '"')  -- sniffing misses quotes that start late in a file
            WHERE state_usps = '{state}'
        )
        SELECT
            location_id,
            lower(any_value(h3_res8_id))                                 AS h3_res8,
            left(any_value(block_geoid), 5)                              AS county_fips,
            bool_or(res)                                                 AS residential,
            bool_or(res AND tech IN ({terr}) AND down >= 100 AND up >= 20 {latency}) AS served_100_20,
            bool_or(res AND tech IN ({reliable}) AND down >= 100 AND up >= 20 {latency}) AS served_100_20_reliable,
            bool_or(res AND tech = {NGSO} AND (lower(brand_name) LIKE '%starlink%'
                    OR lower(brand_name) LIKE '%space exploration%'))   AS starlink_listed
        FROM rows
        GROUP BY location_id
    """


def build_state(state: str, cfg: dict, root: Path = LOCATIONS_DIR, out_dir: Path = PROCESSED,
                con: duckdb.DuckDBPyConnection | None = None) -> dict:
    state = state.upper()
    files = state_files(state, root)
    as_of = check_as_of(files, cfg["fcc"].get("as_of"))
    con = con or duckdb.connect()
    # A big state (CA has roughly 10-12 million locations and many rows per location) doesn't fit in memory
    # in order; without insertion order DuckDB can stream the write and spill the grouping to its temp folder.
    con.execute("SET preserve_insertion_order = false")
    cols = {r[0] for r in con.execute(
        "DESCRIBE SELECT * FROM read_csv(?, all_varchar = true, header = true)", [str(files[0])]).fetchall()}
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        raise SystemExit(f"{files[0].name} lacks columns {missing}. Found: {sorted(cols)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"locations_{state.lower()}.parquet"
    rel = con.sql(location_sql(files, state, bool(cfg["capacity"]["require_low_latency"])))
    rel.write_parquet(str(out))
    n, res, served, star, no_hex = con.execute(f"""
        SELECT count(*), count(*) FILTER (WHERE residential), count(*) FILTER (WHERE residential AND served_100_20),
               count(*) FILTER (WHERE residential AND starlink_listed),
               count(*) FILTER (WHERE residential AND (h3_res8 IS NULL OR county_fips IS NULL))
        FROM read_parquet('{out}')""").fetchone()
    return {"state": state, "files": len(files), "as_of": as_of, "locations": n, "residential": res,
            "served_100_20": served, "starlink_listed": star, "no_hex_or_county": no_hex,
            "technologies": sorted({tech_from_name(f.name) for f in files}), "out": out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="FCC location files -> one row per location, per capacity state.")
    ap.add_argument("--state", help="one state code; default: every state in capacity.states")
    args = ap.parse_args(argv)
    cfg = config()
    states = [args.state.upper()] if args.state else [s.upper() for s in cfg["capacity"]["states"]]
    for st in states:
        s = build_state(st, cfg)
        res = s["residential"] or 1
        print(f"{st}: {s['files']} files, as of {s['as_of'] or 'unknown (file names not recognised)'}: "
              f"{', '.join(s['technologies'])}")
        print(f"  {s['locations']:,} locations, {s['residential']:,} residential; terrestrial 100/20 at "
              f"{s['served_100_20'] / res:.1%}; Starlink listed at {s['starlink_listed'] / res:.1%}")
        if s["no_hex_or_county"]:
            print(f"  WARNING: {s['no_hex_or_county']:,} residential locations have no hex or census block")
        if not s["starlink_listed"]:
            print("  WARNING: Starlink lists no location: download the Non-geostationary Satellite (NGSO) file too")
        print(f"  Wrote {s['out']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
