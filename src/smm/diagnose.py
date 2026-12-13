"""Look behind the weekend 1 numbers: which counties failed to join, and which have low Starlink coverage.

`make diagnose` prints:
1. ACS counties with no FCC row, and FCC counties with no ACS row. If Connecticut is the cause,
   one side shows the 9 planning regions (09110-09190) and the other the 8 old counties (09001-09015).
2. The counties with the lowest Starlink coverage, with the raw value from the FCC file.
"""
import duckdb

from smm.check_starlink_coverage import build_coverage_view, starlink_ids
from smm.load_fcc import columns, register
from smm.paths import PROCESSED, RAW_FCC, config


def unmatched(con: duckdb.DuckDBPyConnection, acs_path, fcc: dict) -> dict:
    area = f"AND area_data_type = '{fcc.get('area_type_total', 'Total')}'" if "area_data_type" in columns(
        con, "fcc_geo_summary") else ""
    con.execute(f"CREATE OR REPLACE TEMP VIEW acs_d AS SELECT * FROM read_parquet('{acs_path}')")
    con.execute(
        f"""
        CREATE OR REPLACE TEMP VIEW fcc_d AS
        SELECT geography_id AS county_fips, any_value(geography_desc) AS fcc_name,
               max(TRY_CAST(total_units AS DOUBLE)) AS fcc_units
        FROM fcc_geo_summary
        WHERE geography_type = '{fcc["geography_type_county"]}' {area}
          AND biz_res = '{fcc["residential_code"]}' AND technology = '{fcc["terrestrial_technology_label"]}'
        GROUP BY 1
        """
    )
    acs_only = con.execute(
        "SELECT county_fips, county_name, households FROM acs_d ANTI JOIN fcc_d USING (county_fips) ORDER BY 1"
    ).fetchall()
    fcc_only = con.execute(
        "SELECT county_fips, fcc_name, fcc_units FROM fcc_d ANTI JOIN acs_d USING (county_fips) ORDER BY 1"
    ).fetchall()
    return {"acs_only": acs_only, "fcc_only": fcc_only}


def lowest_coverage(con: duckdb.DuckDBPyConnection, ids: list[str], fcc: dict, n: int = 10) -> list[tuple]:
    build_coverage_view(
        con, ids, fcc["geography_type_county"], fcc.get("area_type_total", "Total"),
        fcc.get("fixed_data_type", "Fixed Broadband"),
    )
    return con.execute(
        f"SELECT geography_id, geography_desc, pct_raw, pct, missing FROM starlink_coverage "
        f"ORDER BY pct, geography_id LIMIT {int(n)}"
    ).fetchall()


def connecticut_hint(u: dict) -> str | None:
    acs_ct = {r[0] for r in u["acs_only"] if r[0].startswith("09")}
    fcc_ct = {r[0] for r in u["fcc_only"] if r[0].startswith("09")}
    new = lambda s: s and all(f >= "09110" for f in s)
    old = lambda s: s and all(f < "09110" for f in s)
    if new(acs_ct) and old(fcc_ct):
        return "Connecticut: ACS uses the 9 planning regions, FCC uses the 8 old counties."
    if old(acs_ct) and new(fcc_ct):
        return "Connecticut: ACS uses the 8 old counties, FCC uses the 9 planning regions."
    return None


def main() -> None:
    cfg = config()["fcc"]
    con = duckdb.connect()
    register(con, RAW_FCC)

    u = unmatched(con, PROCESSED / "acs_county.parquet", cfg)
    print(f"ACS counties with no FCC row ({len(u['acs_only'])}):")
    for fips, name, hh in u["acs_only"]:
        print(f"  {fips}  {name}  households={hh}")
    print(f"FCC counties with no ACS row ({len(u['fcc_only'])}):")
    for fips, name, units in u["fcc_only"]:
        print(f"  {fips}  {name}  units={units}")
    hint = connecticut_hint(u)
    print(hint or "Connecticut pattern not found; read the lists above.")

    print("\nLowest Starlink coverage (raw = value in the FCC file, pct = after scaling to 0-1):")
    for fips, name, raw, pct, missing in lowest_coverage(con, starlink_ids(con, cfg), cfg):
        print(f"  {fips}  {name}  raw={raw}  pct={pct:.3f}{'  (no Starlink row)' if missing else ''}")


if __name__ == "__main__":
    main()
