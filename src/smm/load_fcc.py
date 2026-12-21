"""Load the hand-downloaded FCC files into DuckDB views, with column checks.

`python -m smm.load_fcc --profile` prints the label values you need for config/weights.yaml.
"""
import sys

import duckdb

from smm.paths import RAW_FCC

FILES = {
    "geo_summary": ["geography_type", "geography_id", "biz_res", "technology", "total_units", "speed_100_20"],
    "provider_summary": ["geography_type", "geography_id", "provider_id", "res_st_pct"],
    "provider_list": ["provider_id"],
}


def register(con: duckdb.DuckDBPyConnection, raw_dir=RAW_FCC) -> None:
    for name, required in FILES.items():
        path = raw_dir / f"{name}.csv"
        if not path.exists():
            sys.exit(f"Missing {path}. See data/raw/fcc/README.md")
        con.execute(f"CREATE OR REPLACE VIEW fcc_{name} AS SELECT * FROM read_csv_auto('{path}', all_varchar=true)")
        cols = columns(con, f"fcc_{name}")
        missing = [c for c in required if c not in cols]
        if missing:
            sys.exit(f"{path.name} lacks columns {missing}. Found: {sorted(cols)}")


def columns(con: duckdb.DuckDBPyConnection, view: str) -> set[str]:
    return {r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()}


def starlink_provider_ids(con: duckdb.DuckDBPyConnection) -> list[str]:
    rows = con.execute(
        """
        SELECT DISTINCT provider_id FROM fcc_provider_list AS p
        WHERE lower(CAST(p AS VARCHAR)) LIKE '%starlink%'
           OR lower(CAST(p AS VARCHAR)) LIKE '%space exploration%'
        """
    ).fetchall()
    return [r[0] for r in rows]


def profile(con: duckdb.DuckDBPyConnection) -> None:
    for col in ["area_data_type", "geography_type", "biz_res", "technology"]:
        try:
            vals = con.execute(f"SELECT DISTINCT {col} FROM fcc_geo_summary ORDER BY 1").fetchall()
            print(f"geo_summary.{col}: {[v[0] for v in vals]}")
        except duckdb.BinderException:
            print(f"geo_summary.{col}: (column not present)")
    print(f"Starlink provider_id candidates: {starlink_provider_ids(con)}")
    # weekend 5: the technology rows the competitor layer reads
    from smm.paths import config

    have = {r[0] for r in con.execute("SELECT DISTINCT technology FROM fcc_geo_summary").fetchall()}
    for key, label in config().get("competition", {}).get("technology_labels", {}).items():
        print(f"competition.technology_labels.{key}: '{label}' {'found' if label in have else 'NOT FOUND, fix it'}")
    lcols = sorted(columns(con, "fcc_provider_list"))
    print(f"provider_list columns (names come from brand_name, holding_company or provider_name): {lcols}")


if __name__ == "__main__":
    c = duckdb.connect()
    register(c)
    if "--profile" in sys.argv:
        profile(c)
