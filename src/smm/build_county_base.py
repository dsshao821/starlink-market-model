"""Join ACS and FCC county data into data/processed/county_base.parquet."""
import sys

import duckdb

from smm.load_fcc import register
from smm.paths import PROCESSED, RAW_FCC, SQL, config


def build(con: duckdb.DuckDBPyConnection, acs_path, cfg: dict) -> duckdb.DuckDBPyRelation:
    fcc = cfg["fcc"]
    if fcc["terrestrial_technology_label"].startswith("TODO"):
        sys.exit("Run `make fcc-profile` and set fcc.terrestrial_technology_label in config/weights.yaml")
    con.execute(f"CREATE OR REPLACE VIEW acs AS SELECT * FROM read_parquet('{acs_path}')")
    sql = (SQL / "county_base.sql").read_text().format(
        county=fcc["geography_type_county"],
        res=fcc["residential_code"],
        terrestrial=fcc["terrestrial_technology_label"],
    )
    return con.sql(sql)


def main() -> None:
    con = duckdb.connect()
    register(con, RAW_FCC)
    rel = build(con, PROCESSED / "acs_county.parquet", config())
    out = PROCESSED / "county_base.parquet"
    rel.write_parquet(str(out))
    n, unmatched = con.execute(
        f"SELECT count(*), count(*) FILTER (WHERE fcc_units IS NULL) FROM read_parquet('{out}')"
    ).fetchone()
    print(f"Wrote {n} counties to {out}; {unmatched} had no FCC match")


if __name__ == "__main__":
    main()
