"""Weekend 1 question: does Starlink's listed coverage vary between counties?

If nearly every county shows near-full coverage, coverage can't be a scoring input,
which is the plan's starting assumption. Either answer goes in the write-up.
"""
import duckdb

from smm.load_fcc import register, starlink_provider_ids
from smm.paths import RAW_FCC, config


def coverage_stats(con: duckdb.DuckDBPyConnection, provider_ids: list[str], county_label: str) -> dict:
    ids = ", ".join(f"'{i}'" for i in provider_ids)
    row = con.execute(
        f"""
        WITH c AS (
            SELECT geography_id, max(TRY_CAST(res_st_pct AS DOUBLE)) AS pct
            FROM fcc_provider_summary
            WHERE geography_type = '{county_label}' AND provider_id IN ({ids})
            GROUP BY 1
        ), scaled AS (
            -- shares may be 0-1 or 0-100; normalise to 0-1
            SELECT CASE WHEN (SELECT max(pct) FROM c) > 1.5 THEN pct / 100 ELSE pct END AS pct FROM c
        )
        SELECT count(*), min(pct), quantile_cont(pct, 0.1), median(pct), quantile_cont(pct, 0.9), max(pct)
        FROM scaled
        """
    ).fetchone()
    keys = ["counties", "min", "p10", "median", "p90", "max"]
    return dict(zip(keys, row))


def main() -> None:
    cfg = config()["fcc"]
    con = duckdb.connect()
    register(con, RAW_FCC)
    ids = [cfg["starlink_provider_id"]] if cfg.get("starlink_provider_id") else starlink_provider_ids(con)
    if not ids:
        raise SystemExit("No Starlink provider_id found; set fcc.starlink_provider_id in config")
    s = coverage_stats(con, ids, cfg["geography_type_county"])
    print("Starlink residential coverage share by county:")
    for k, v in s.items():
        print(f"  {k:>8}: {v:.3f}" if isinstance(v, float) else f"  {k:>8}: {v}")
    if s["p10"] is not None and s["p10"] >= 0.9:
        print("Verdict: coverage barely varies; leave it out of the score.")
    else:
        print("Verdict: coverage varies enough to consider as an input.")


if __name__ == "__main__":
    main()
