"""Weekend 5: the competitor layer -> two parquet files in data/processed/.

- county_competitors.parquet  one row per county: 100/20 availability by technology, competitive
                              pressure, provider counts, satellite share before Starlink and the
                              conversion-target flag
- county_providers.parquet    one row per county and provider name, with its kind and coverage

It needs no new FCC downloads, only the three files from weekend 1, plus one older ACS pull:

- 100/20 availability by technology (cable, fiber, fixed wireless) comes from the FCC Fixed Broadband
  Summary by Geography Type, the same file as the need input, which has a row per technology.
- Providers come from the FCC Provider Summary by Geography Type (each provider's share of a county's
  homes) joined to the Provider List for the name. That file has no technology or speed split, so a
  provider counts whatever it sells there. Provider by technology at 100/20 needs the location-level
  files, which the plan brings in for a few states in weekend 7.
- Satellite share before Starlink comes from ACS 2015-2019 (`make acs-pre-starlink`). Starlink's
  public beta began in October 2020, so that share is high-orbit satellite (Viasat, HughesNet).

Competitive pressure = cable share + fiber share + fixed_wireless_weight x fixed wireless share, each
at 100/20: roughly how many terrestrial 100/20 options a home has, with fixed wireless counted extra.
The score turns it into a percentile where less pressure ranks higher (smm.score_v1).
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

from smm.load_fcc import columns, register, starlink_provider_ids
from smm.paths import PROCESSED, RAW_FCC, config

TECH_KEYS = ("cable", "fiber", "fixed_wireless", "cable_or_fiber")
ACS_PRE = PROCESSED / "acs_county_pre_starlink.parquet"


def _q(s: str) -> str:
    """A config value inside a SQL string literal."""
    return str(s).replace("'", "''")


def check_technology_labels(con: duckdb.DuckDBPyConnection, cfg: dict) -> None:
    """Stop with the real technology values if a configured label isn't in the geography summary."""
    labels = cfg["competition"]["technology_labels"]
    have = {r[0] for r in con.execute("SELECT DISTINCT technology FROM fcc_geo_summary").fetchall()}
    wrong = {k: v for k, v in labels.items() if v not in have}
    if wrong:
        sys.exit(
            f"competition.technology_labels in config/weights.yaml don't match the FCC file: {wrong}.\n"
            f"Technology values in geo_summary.csv: {sorted(v for v in have if v)}"
        )


def build_technology_view(con: duckdb.DuckDBPyConnection, cfg: dict) -> None:
    """TEMP VIEW comp_tech: one row per county with the share of homes offered 100/20 by each technology.

    Only counties with an 'Any Terrestrial' row (the need input) are kept. A technology with no row in
    such a county is offered to none of its homes, so it counts as 0.
    """
    fcc, labels = cfg["fcc"], cfg["competition"]["technology_labels"]
    check_technology_labels(con, cfg)
    terr = fcc["terrestrial_technology_label"]
    wanted = ", ".join(f"'{_q(v)}'" for v in [terr, *labels.values()])
    area = (f"AND area_data_type = '{_q(fcc.get('area_type_total', 'Total'))}'"
            if "area_data_type" in columns(con, "fcc_geo_summary") else "")
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW comp_tech_rows AS
        SELECT geography_id AS county_fips, technology, TRY_CAST(speed_100_20 AS DOUBLE) AS v
        FROM fcc_geo_summary
        WHERE geography_type = '{_q(fcc["geography_type_county"])}' {area}
          AND biz_res = '{_q(fcc["residential_code"])}' AND technology IN ({wanted})
    """)
    dupes = con.execute("""SELECT county_fips, technology, count(*) FROM comp_tech_rows
                           GROUP BY 1, 2 HAVING count(*) > 1 LIMIT 5""").fetchall()
    if dupes:
        raise ValueError(f"More than one geography summary row per county and technology, e.g. {dupes}. "
                         "Run `make fcc-profile` and add a filter for the extra column.")
    picks = ",\n".join(
        f"coalesce(max(v) FILTER (WHERE technology = '{_q(labels[k])}'), 0) / d AS share_{k}_100_20"
        for k in TECH_KEYS)
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW comp_tech AS
        WITH scale AS (SELECT CASE WHEN max(v) > 1.5 THEN 100.0 ELSE 1.0 END AS d FROM comp_tech_rows)
        SELECT county_fips,
               {picks}
        FROM comp_tech_rows, scale
        GROUP BY county_fips, d
        HAVING count(*) FILTER (WHERE technology = '{_q(terr)}') = 1
    """)


def build_provider_view(con: duckdb.DuckDBPyConnection, cfg: dict) -> None:
    """TEMP VIEW comp_providers: one row per county and provider name.

    Several provider_ids can share a name (one company filing under more than one id); they become one
    row whose coverage is the largest of theirs, because the file can't say how much they overlap.
    """
    fcc, comp = cfg["fcc"], cfg["competition"]
    pcols = columns(con, "fcc_provider_summary")
    fixed = f"AND data_type = '{_q(fcc.get('fixed_data_type', 'Fixed Broadband'))}'" if "data_type" in pcols else ""
    area = f"AND area_data_type = '{_q(fcc.get('area_type_total', 'Total'))}'" if "area_data_type" in pcols else ""
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW comp_prov_rows AS
        SELECT geography_id AS county_fips, provider_id, TRY_CAST(res_st_pct AS DOUBLE) AS v
        FROM fcc_provider_summary
        WHERE geography_type = '{_q(fcc["geography_type_county"])}' {fixed} {area}
    """)
    dupes = con.execute("""SELECT county_fips, provider_id, count(*) FROM comp_prov_rows
                           GROUP BY 1, 2 HAVING count(*) > 1 LIMIT 5""").fetchall()
    if dupes:
        raise ValueError(f"More than one provider summary row per county and provider, e.g. {dupes}. "
                         "Run `make fcc-profile` and add a filter for the extra column.")
    lcols = columns(con, "fcc_provider_list")
    name_cols = [c for c in ("brand_name", "holding_company", "provider_name") if c in lcols]
    name = (f"coalesce({', '.join(f'nullif(trim({c}), {chr(39)}{chr(39)})' for c in name_cols)}, provider_id)"
            if name_cols else "provider_id")
    starlink = [_q(i) for i in (fcc.get("starlink_provider_id") and [fcc["starlink_provider_id"]]
                                or starlink_provider_ids(con))]
    starlink_in = ", ".join(f"'{i}'" for i in starlink) or "NULL"

    def like_any(words: list[str]) -> str:
        return " OR ".join(f"lower(name) LIKE '%{_q(w.lower())}%'" for w in words) or "false"

    sat = comp["satellite_names"]
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW comp_names AS
        SELECT provider_id, any_value({name}) AS name FROM fcc_provider_list GROUP BY 1
    """)
    con.execute(f"""
        CREATE OR REPLACE TEMP VIEW comp_providers AS
        WITH scale AS (SELECT CASE WHEN max(v) > 1.5 THEN 100.0 ELSE 1.0 END AS d FROM comp_prov_rows),
        named AS (
            SELECT r.county_fips, r.provider_id, r.v / scale.d AS coverage,
                   coalesce(n.name, r.provider_id) AS name
            FROM comp_prov_rows r CROSS JOIN scale LEFT JOIN comp_names n USING (provider_id)
            WHERE r.v > 0
        ),
        kinds AS (
            SELECT *,
                CASE WHEN provider_id IN ({starlink_in}) THEN 'starlink'
                     WHEN {like_any(sat.get("other_leo", []))} THEN 'other_leo'
                     WHEN {like_any(sat.get("gso", []))} THEN 'gso_satellite'
                     ELSE 'terrestrial' END AS kind
            FROM named
        )
        SELECT county_fips, name AS provider, kind,
               kind = 'terrestrial' AND ({like_any(comp.get("wireless_carrier_names", []))})
                                                            AS wireless_carrier,
               max(coverage)                                AS coverage,
               count(*)                                     AS provider_ids
        FROM kinds
        GROUP BY 1, 2, 3, 4
    """)


def build(con: duckdb.DuckDBPyConnection, cfg: dict, acs_pre: Path | str | None = None) -> duckdb.DuckDBPyRelation:
    """The county_competitors relation. Needs the fcc_* views (smm.load_fcc.register)."""
    comp = cfg["competition"]
    fw_w = float(comp["fixed_wireless_weight"])
    min_cov = float(comp["provider_min_coverage"])
    if fw_w < 0 or not 0 <= min_cov <= 1:
        raise SystemExit("competition.fixed_wireless_weight must be >= 0 and provider_min_coverage between 0 and 1")
    build_technology_view(con, cfg)
    build_provider_view(con, cfg)
    if acs_pre is not None and Path(acs_pre).exists():
        con.execute(f"""CREATE OR REPLACE TEMP VIEW comp_acs_pre AS
                        SELECT county_fips, households AS households_pre_starlink,
                               hh_satellite / nullif(households, 0) AS satellite_share_pre_starlink
                        FROM read_parquet('{_q(acs_pre)}')""")
    else:
        con.execute("""CREATE OR REPLACE TEMP VIEW comp_acs_pre AS
                       SELECT NULL::VARCHAR AS county_fips, NULL::DOUBLE AS households_pre_starlink,
                              NULL::DOUBLE AS satellite_share_pre_starlink WHERE false""")
    return con.sql(f"""
        WITH prov AS (
            SELECT county_fips,
                   count(*) FILTER (WHERE kind = 'terrestrial' AND coverage >= {min_cov}) AS terrestrial_providers,
                   count(*) FILTER (WHERE wireless_carrier AND coverage >= {min_cov})
                                                                           AS wireless_carrier_providers,
                   count(*) FILTER (WHERE kind = 'gso_satellite' AND coverage >= {min_cov}) AS gso_satellite_providers
            FROM comp_providers GROUP BY 1
        ),
        joined AS (
            SELECT t.*,
                   t.share_cable_100_20 + t.share_fiber_100_20 + {fw_w} * t.share_fixed_wireless_100_20
                                                                           AS competitive_pressure,
                   coalesce(p.terrestrial_providers, 0)                    AS terrestrial_providers,
                   coalesce(p.wireless_carrier_providers, 0)        AS wireless_carrier_providers,
                   coalesce(p.gso_satellite_providers, 0)                  AS gso_satellite_providers,
                   a.households_pre_starlink,
                   a.satellite_share_pre_starlink,
                   a.households_pre_starlink * a.satellite_share_pre_starlink AS satellite_hh_pre_starlink
            FROM comp_tech t
            LEFT JOIN prov p USING (county_fips)
            LEFT JOIN comp_acs_pre a USING (county_fips)
        )
        SELECT *,
            CASE WHEN satellite_share_pre_starlink IS NOT NULL THEN
                percent_rank() OVER (PARTITION BY satellite_share_pre_starlink IS NULL
                                     ORDER BY satellite_share_pre_starlink) END AS satellite_pre_starlink_pct,
            CASE WHEN satellite_share_pre_starlink IS NULL THEN NULL
                 ELSE percent_rank() OVER (PARTITION BY satellite_share_pre_starlink IS NULL
                                           ORDER BY satellite_share_pre_starlink)
                          >= {float(comp["conversion_min_satellite_pct"])}
                      AND share_cable_or_fiber_100_20 < {float(comp["conversion_max_wired_share"])}
            END                                                             AS conversion_target
        FROM joined
        ORDER BY county_fips
    """)


def main() -> None:
    cfg = config()
    con = duckdb.connect()
    register(con, RAW_FCC)
    if not ACS_PRE.exists():
        print(f"WARNING: {ACS_PRE.name} is missing, so the conversion-target flag will be empty. "
              "Run `make acs-pre-starlink` first.")
    rel = build(con, cfg, ACS_PRE)
    out, prov_out = PROCESSED / "county_competitors.parquet", PROCESSED / "county_providers.parquet"
    rel.write_parquet(str(out))
    con.sql("SELECT * FROM comp_providers ORDER BY county_fips, coverage DESC, provider").write_parquet(str(prov_out))
    s = con.execute(f"""
        SELECT count(*), round(median(competitive_pressure), 2), round(max(competitive_pressure), 2),
               round(median(share_fixed_wireless_100_20), 3), median(terrestrial_providers),
               count(*) FILTER (WHERE conversion_target), count(satellite_share_pre_starlink)
        FROM read_parquet('{out}')""").fetchall()[0]
    print(f"Wrote {s[0]} counties to {out}")
    print(f"  competitive pressure: median {s[1]}, max {s[2]} (terrestrial 100/20 options per home, fixed wireless x"
          f"{cfg['competition']['fixed_wireless_weight']})")
    print(f"  median share of homes with fixed wireless 100/20: {s[3]}; median terrestrial providers: {s[4]}")
    print(f"  conversion targets: {s[5]} of {s[6]} counties with a pre-Starlink satellite share")
    n = con.execute(f"SELECT count(*), count(DISTINCT provider) FROM read_parquet('{prov_out}')").fetchall()[0]
    print(f"Wrote {n[0]} county-provider rows ({n[1]} provider names) to {prov_out}")


if __name__ == "__main__":
    main()
