"""Weekend 1 question: does Starlink's listed coverage vary between counties?

If nearly every county shows near-full coverage, coverage can't be a scoring input,
which is the plan's starting assumption. Either answer goes in the write-up.
"""
import duckdb

from smm.load_fcc import columns, register, starlink_provider_ids
from smm.paths import RAW_FCC, config


def build_coverage_view(
    con: duckdb.DuckDBPyConnection,
    provider_ids: list[str],
    county_label: str,
    area_total: str = "Total",
    fixed_data_type: str = "Fixed Broadband",
) -> None:
    """Create TEMP VIEW starlink_coverage: one row per county in the FCC geography summary.

    - Only fixed broadband rows, and only the Total area rows where the file has an area column.
    - A county with no Starlink row counts as 0%, rather than dropping out.
    - More than one row for the same county and provider after those filters is an error,
      because taking the max would hide which row is right.
    """
    ids = ", ".join(f"'{i}'" for i in provider_ids)
    geo_area = f"AND area_data_type = '{area_total}'" if "area_data_type" in columns(con, "fcc_geo_summary") else ""
    prov_cols = columns(con, "fcc_provider_summary")
    prov_area = f"AND area_data_type = '{area_total}'" if "area_data_type" in prov_cols else ""
    prov_fixed = f"AND data_type = '{fixed_data_type}'" if "data_type" in prov_cols else ""

    con.execute(
        f"""
        CREATE OR REPLACE TEMP VIEW starlink_rows AS
        SELECT geography_id, provider_id, TRY_CAST(res_st_pct AS DOUBLE) AS pct
        FROM fcc_provider_summary
        WHERE geography_type = '{county_label}' AND provider_id IN ({ids}) {prov_fixed} {prov_area}
        """
    )
    dupes = con.execute(
        """
        SELECT geography_id, provider_id, count(*) AS n FROM starlink_rows
        GROUP BY 1, 2 HAVING count(*) > 1 ORDER BY n DESC LIMIT 5
        """
    ).fetchall()
    if dupes:
        raise ValueError(
            f"Provider summary has more than one Starlink row per county after filtering, e.g. {dupes}. "
            "Run `make fcc-profile` and add a filter for the extra column."
        )

    con.execute(
        f"""
        CREATE OR REPLACE TEMP VIEW starlink_coverage AS
        WITH counties AS (
            SELECT geography_id, any_value(geography_desc) AS geography_desc FROM fcc_geo_summary
            WHERE geography_type = '{county_label}' {geo_area}
            GROUP BY 1
        ), per_county AS (
            -- several Starlink provider_ids in one county: take the best-covered one
            SELECT geography_id, max(pct) AS pct FROM starlink_rows GROUP BY 1
        ), scale AS (
            -- shares may be 0-1 or 0-100; normalise to 0-1
            SELECT CASE WHEN max(pct) > 1.5 THEN 100.0 ELSE 1.0 END AS d FROM per_county
        )
        SELECT c.geography_id, c.geography_desc, p.pct AS pct_raw,
               coalesce(p.pct / (SELECT d FROM scale), 0) AS pct, p.pct IS NULL AS missing
        FROM counties c LEFT JOIN per_county p USING (geography_id)
        """
    )


def coverage_stats(
    con: duckdb.DuckDBPyConnection,
    provider_ids: list[str],
    county_label: str,
    area_total: str = "Total",
    fixed_data_type: str = "Fixed Broadband",
) -> dict:
    """Starlink residential coverage share for every county; see build_coverage_view."""
    build_coverage_view(con, provider_ids, county_label, area_total, fixed_data_type)
    row = con.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE missing),
               min(pct), quantile_cont(pct, 0.1), median(pct), quantile_cont(pct, 0.9), max(pct)
        FROM starlink_coverage
        """
    ).fetchone()
    keys = ["counties", "no_starlink_row", "min", "p10", "median", "p90", "max"]
    return dict(zip(keys, row))


def starlink_ids(con: duckdb.DuckDBPyConnection, cfg: dict) -> list[str]:
    ids = [cfg["starlink_provider_id"]] if cfg.get("starlink_provider_id") else starlink_provider_ids(con)
    if not ids:
        raise SystemExit("No Starlink provider_id found; set fcc.starlink_provider_id in config")
    return ids


def main() -> None:
    cfg = config()["fcc"]
    con = duckdb.connect()
    register(con, RAW_FCC)
    ids = starlink_ids(con, cfg)
    s = coverage_stats(
        con,
        ids,
        cfg["geography_type_county"],
        cfg.get("area_type_total", "Total"),
        cfg.get("fixed_data_type", "Fixed Broadband"),
    )
    print("Starlink residential coverage share by county (counties with no Starlink row count as 0):")
    for k, v in s.items():
        print(f"  {k:>15}: {v:.3f}" if isinstance(v, float) else f"  {k:>15}: {v}")
    if s["p10"] is not None and s["p10"] >= 0.9:
        print("Verdict: coverage barely varies; leave it out of the score.")
    else:
        print("Verdict: coverage varies enough to consider as an input.")


if __name__ == "__main__":
    main()
