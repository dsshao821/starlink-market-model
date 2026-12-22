"""Weekend 7: BEAD awards for the capacity states -> data/processed/bead_locations.parquet.

There is no national BEAD award file. Each state's final proposal lists its awarded locations in
NTIA's format: a locations file (location id, project id, FCC technology code), a projects file
(project id, subgrantee UEI) and a subgrantees file (UEI, name). BroadbandExpanded (ACLP at New York
Law School) compiles every state's into one set, which is what this reads; a state's own files in
the same format work too. See data/raw/bead/README.md.

Writes one row per awarded location in the capacity states:

- state, location_id, project_id, technology (FCC code), awardee (subgrantee name)
- terrestrial, fiber   the award brings fiber, cable, fixed wireless or copper (window closing)
- spacex, amazon_leo   the award goes to Starlink or Amazon Leo (low-orbit satellite)

    python -m smm.bead            # build
    python -m smm.bead --profile  # print each file's columns and the values that matter
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

from smm.paths import PROCESSED, ROOT, config

RAW_BEAD = ROOT / "data" / "raw" / "bead"


def find_file(stem: str, raw: Path = RAW_BEAD) -> Path:
    """data/raw/bead/LOCATION.parquet, location.csv, fp_locations.csv ... (any case)."""
    hits = sorted(p for p in raw.glob("*") if p.suffix.lower() in (".parquet", ".csv")
                  and stem.lower() in p.stem.lower())
    exact = [p for p in hits if p.stem.lower() == stem.lower()]
    if exact:
        return exact[0]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise SystemExit(f"No {stem}.parquet or {stem}.csv in {raw}. See data/raw/bead/README.md")
    raise SystemExit(f"Several files match {stem} in {raw}: {[p.name for p in hits]}. Keep one.")


def view(con: duckdb.DuckDBPyConnection, name: str, path: Path) -> list[str]:
    lit = "'" + str(path).replace("'", "''") + "'"
    reader = f"read_parquet({lit})" if path.suffix.lower() == ".parquet" \
        else f"read_csv({lit}, all_varchar = true, header = true)"
    con.execute(f"CREATE OR REPLACE VIEW {name} AS SELECT * FROM {reader}")
    return [r[0] for r in con.execute(f"DESCRIBE {name}").fetchall()]


def pick(cols: list[str], candidates: list[str], what: str, file: str, required: bool = True) -> str | None:
    """The first candidate present in cols, ignoring case, spaces and underscores."""
    def norm(s: str) -> str:
        return "".join(ch for ch in s.lower() if ch.isalnum())
    by_norm = {norm(c): c for c in cols}
    for cand in candidates:
        if norm(cand) in by_norm:
            return by_norm[norm(cand)]
    if required:
        raise SystemExit(f"{file} has no {what} column (looked for {candidates}). Its columns: {cols}. "
                         f"Add the right name to bead.columns.{what} in config/weights.yaml.")
    return None


def q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def _like_any(col: str, names: list[str]) -> str:
    return "(" + " OR ".join(f"lower({col}) LIKE '%{n.lower()}%'" for n in names) + ")"


def build_sql(con: duckdb.DuckDBPyConnection, cfg: dict, raw: Path = RAW_BEAD) -> str:
    b, cols = cfg["bead"], cfg["bead"]["columns"]
    lf, pf, sf = (find_file(b["files"][k], raw) for k in ("locations", "projects", "subgrantees"))
    lc, pc, sc = view(con, "bead_loc", lf), view(con, "bead_proj", pf), view(con, "bead_sub", sf)
    l_state = pick(lc, cols["state"], "state", lf.name, required=False)
    p_state = pick(pc, cols["state"], "state", pf.name, required=False)
    s_state = pick(sc, cols["state"], "state", sf.name, required=False)
    l_loc = pick(lc, cols["location_id"], "location_id", lf.name)
    l_proj = pick(lc, cols["project_id"], "project_id", lf.name)
    l_tech = pick(lc, cols["technology"], "technology", lf.name)
    p_proj = pick(pc, cols["project_id"], "project_id", pf.name)
    p_uei = pick(pc, cols["uei"], "uei", pf.name)
    s_uei = pick(sc, cols["uei"], "uei", sf.name)
    s_name = pick(sc, cols["name"], "name", sf.name)
    if not (l_state or p_state):
        raise SystemExit(f"Neither {lf.name} nor {pf.name} has a state column, so awards can't be split by state.")
    state_expr = f"upper(coalesce(CAST(l.{q(l_state)} AS VARCHAR), CAST(p.{q(p_state)} AS VARCHAR)))" \
        if l_state and p_state else f"upper(CAST({'l.' + q(l_state) if l_state else 'p.' + q(p_state)} AS VARCHAR))"
    # project ids repeat between states in a national compilation, so join on the state when both files have it
    proj_join = f"CAST(l.{q(l_proj)} AS VARCHAR) = CAST(p.{q(p_proj)} AS VARCHAR)"
    if l_state and p_state:
        proj_join += f" AND upper(CAST(l.{q(l_state)} AS VARCHAR)) = upper(CAST(p.{q(p_state)} AS VARCHAR))"
    sub_join = f"CAST(p.{q(p_uei)} AS VARCHAR) = CAST(s.{q(s_uei)} AS VARCHAR)"
    if p_state and s_state:
        sub_join += f" AND upper(CAST(p.{q(p_state)} AS VARCHAR)) = upper(CAST(s.{q(s_state)} AS VARCHAR))"
    sub = f"(SELECT * FROM bead_sub QUALIFY row_number() OVER (PARTITION BY {q(s_uei)}" \
          f"{', ' + q(s_state) if s_state else ''} ORDER BY {q(s_name)}) = 1)"
    states = ", ".join(f"'{s.upper()}'" for s in cfg["capacity"]["states"])
    codes = lambda key: ", ".join(str(int(c)) for c in b[key])  # noqa: E731
    return f"""
        WITH awards AS (
            SELECT {state_expr}                                       AS state,
                   CAST(l.{q(l_loc)} AS VARCHAR)                      AS location_id,
                   CAST(l.{q(l_proj)} AS VARCHAR)                     AS project_id,
                   TRY_CAST(TRY_CAST(l.{q(l_tech)} AS DOUBLE) AS INTEGER) AS technology,
                   CAST(s.{q(s_name)} AS VARCHAR)                     AS awardee
            FROM bead_loc l
            LEFT JOIN bead_proj p ON {proj_join}
            LEFT JOIN {sub} s ON {sub_join}
        )
        SELECT *,
               technology IN ({codes('terrestrial_codes')})            AS terrestrial,
               technology IN ({codes('fiber_codes')})                  AS fiber,
               technology IN ({codes('leo_codes')}) AND {_like_any('awardee', b['spacex_names'])}     AS spacex,
               technology IN ({codes('leo_codes')}) AND {_like_any('awardee', b['amazon_leo_names'])} AS amazon_leo
        FROM awards
        WHERE state IN ({states}) AND location_id IS NOT NULL
        -- one row per location: a location in two projects keeps the first by project id
        QUALIFY row_number() OVER (PARTITION BY state, location_id ORDER BY project_id) = 1
    """


def build(cfg: dict, raw: Path = RAW_BEAD, out: Path | None = None) -> dict:
    con = duckdb.connect()
    out = out or PROCESSED / "bead_locations.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    con.sql(build_sql(con, cfg, raw)).write_parquet(str(out))
    rows = con.execute(f"""
        SELECT state, count(*), count(*) FILTER (WHERE terrestrial), count(*) FILTER (WHERE fiber),
               count(*) FILTER (WHERE spacex), count(*) FILTER (WHERE amazon_leo),
               count(*) FILTER (WHERE technology IS NULL), count(*) FILTER (WHERE awardee IS NULL)
        FROM read_parquet('{out}') GROUP BY 1 ORDER BY 1""").fetchall()
    keys = ("locations", "terrestrial", "fiber", "spacex", "amazon_leo", "no_technology", "no_awardee")
    return {"out": out, "states": {r[0]: dict(zip(keys, r[1:])) for r in rows}}


def profile(cfg: dict, raw: Path = RAW_BEAD) -> None:
    con = duckdb.connect()
    b = cfg["bead"]
    for key in ("locations", "projects", "subgrantees"):
        f = find_file(b["files"][key], raw)
        cols = view(con, "x", f)
        n = con.execute("SELECT count(*) FROM x").fetchone()[0]
        print(f"{key}: {f.name}, {n:,} rows, columns {cols}")
    try:
        build_sql(con, cfg, raw)
    except SystemExit as e:
        print(f"Column check failed: {e}")
        return
    print("Column check: every column was found.")
    rel = con.sql(build_sql(con, cfg, raw))
    con.register("awards", rel)
    for st, tech, n in con.execute("SELECT state, technology, count(*) FROM awards GROUP BY 1, 2 ORDER BY 1, 3 DESC").fetchall():
        print(f"  {st} technology {tech}: {n:,} locations")
    for st, name, tech, n in con.execute(
            "SELECT state, awardee, any_value(technology), count(*) FROM awards GROUP BY 1, 2 "
            "QUALIFY row_number() OVER (PARTITION BY state ORDER BY count(*) DESC) <= 8 ORDER BY 1, 4 DESC").fetchall():
        print(f"  {st} {name!s:<60} tech {tech}: {n:,}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="BEAD awards for the capacity states.")
    ap.add_argument("--profile", action="store_true", help="print the files' columns and values; build nothing")
    args = ap.parse_args(argv)
    cfg = config()
    if args.profile:
        profile(cfg)
        return 0
    s = build(cfg)
    for st, v in s["states"].items():
        print(f"{st}: {v['locations']:,} award locations: {v['terrestrial']:,} terrestrial ({v['fiber']:,} fiber), "
              f"{v['spacex']:,} Starlink, {v['amazon_leo']:,} Amazon Leo")
        if v["no_awardee"]:
            print(f"  WARNING: {v['no_awardee']:,} have no awardee name (project or subgrantee didn't join)")
        if v["no_technology"]:
            print(f"  WARNING: {v['no_technology']:,} have no technology code")
    missing = {s.upper() for s in cfg["capacity"]["states"]} - set(s["states"])
    if missing:
        print(f"WARNING: no awards found for {sorted(missing)}")
    print(f"Wrote {s['out']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
