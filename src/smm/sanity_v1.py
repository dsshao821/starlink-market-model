"""Sanity checks on the v1 score: hard checks that stop with an error, then tables to read by eye.

`make sanity` prints tier counts, the top 25 and bottom 25 counties by score, the known
counties from config, and how many counties have Ookla data.
"""
import sys

import duckdb

from smm.paths import PROCESSED, config

COLS = """county_fips, county_name, tier, round(score) AS score, round(unserved_hh) AS market_hh,
          round(unserved_hh_all) AS unserved_all, round(rural_share_unserved, 2) AS rural_share,
          round(fit, 3) AS fit, round(p_need, 2) AS need, round(p_ability, 2) AS pay,
          round(p_headroom, 2) AS headroom, round(median_tile_down_mbps) AS ookla_mbps,
          round(share_terrestrial_100_20, 3) AS terr_100_20, median_hh_income AS income"""


def hard_checks(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Problems that mean the score is wrong, not just surprising. Empty list = all good."""
    q = lambda sql: con.execute(sql).fetchall()[0]
    problems = []
    n, dup = q("SELECT count(*), count(*) - count(DISTINCT county_fips) FROM score")
    if dup:
        problems.append(f"{dup} duplicate counties")
    bad = q("""SELECT count(*) FROM score WHERE tier <> 'Insufficient data' AND (
               score IS NULL OR fit IS NULL OR fit <= 0 OR fit > 1
               OR least(p_need, p_ability, p_headroom) <= 0 OR greatest(p_need, p_ability, p_headroom) > 1)""")[0]
    if bad:
        problems.append(f"{bad} scored counties have a missing or out-of-range input, fit or score")
    tiers = dict(con.execute("SELECT tier, count(*) FROM score GROUP BY 1").fetchall())
    for t in ("Push", "Grow", "Low priority"):
        if not tiers.get(t):
            problems.append(f"no county is in tier {t}")
    if tiers.get("Insufficient data", 0) > 0.02 * n:
        problems.append(f"{tiers['Insufficient data']} of {n} counties lack data (over 2%)")
    # the geometric mean should never rank a county high when one input is at the floor
    floor = config()["score_v1"]["rank_floor"]
    weak_top = q(f"""SELECT count(*) FROM score WHERE tier = 'Push'
                     AND least(p_need, p_ability, p_headroom) <= {floor}""")[0]
    if weak_top:
        problems.append(f"{weak_top} Push counties have an input at the floor")
    return problems


def sensitivity(con: duckdb.DuckDBPyConnection) -> None:
    """How much the urban weight matters: rank of the first known county, and how many of the top 25
    are counties that are already 94%+ served by terrestrial 100/20 (mostly big metros)."""
    cfg = config()
    first = next(iter(cfg["sanity"]["known_counties"]))
    print(f"\nUrban weight sensitivity (config uses {cfg['score_v1']['urban_weight']}; rank is for {first})")
    print("urban_weight | rank_of_first_known | top25_that_are_94pct_served")
    for w in (0.1, 0.25, 0.5, 1.0):
        ranked = f"""WITH adj AS (
            SELECT county_fips, share_terrestrial_100_20 AS terr,
                   unserved_hh_all * CASE WHEN rural_share_unserved IS NULL THEN 1
                                          ELSE rural_share_unserved + {w} * (1 - rural_share_unserved) END * fit AS s
            FROM score WHERE fit IS NOT NULL),
            r AS (SELECT *, rank() OVER (ORDER BY s DESC) AS rk FROM adj)"""
        rk = con.execute(f"{ranked} SELECT rk FROM r WHERE county_fips = '{first}'").fetchall()
        top = con.execute(f"{ranked} SELECT count(*) FILTER (WHERE terr >= 0.94) FROM r WHERE rk <= 25").fetchall()[0][0]
        print(f"{w:>12} | {rk[0][0] if rk else '':>19} | {top}")


def show(con: duckdb.DuckDBPyConnection, title: str, sql: str) -> None:
    rel = con.sql(sql)
    print(f"\n{title}")
    print(" | ".join(rel.columns))
    for row in rel.fetchall():
        print(" | ".join("" if v is None else str(v) for v in row))


def main() -> None:
    con = duckdb.connect()
    con.execute(f"CREATE VIEW score AS SELECT * FROM read_parquet('{PROCESSED / 'county_score_v1.parquet'}')")

    problems = hard_checks(con)
    for p in problems:
        print(f"FAIL: {p}")
    if not problems:
        print("Hard checks passed.")

    print("(unserved_all is the plain count of households without terrestrial 100/20; the score uses the urban-weighted market_hh)")
    show(con, "Tiers", """SELECT tier, count(*) AS counties, round(sum(unserved_hh_all)) AS unserved_all,
                          round(median(median_hh_income)) AS median_income FROM score GROUP BY 1 ORDER BY 2 DESC""")
    show(con, "Ookla coverage", """SELECT count(*) FILTER (WHERE has_ookla) AS with_ookla,
                                   count(*) FILTER (WHERE NOT has_ookla) AS fcc_only, count(*) AS counties FROM score""")
    # a county with unserved households but no Urban/Rural rows would silently keep its full count;
    # fully served counties (no unserved households) have nothing to split, so they don't count
    no_split = con.execute("""SELECT count(*) FROM score WHERE tier <> 'Insufficient data'
                              AND unserved_hh_all > 0 AND rural_share_unserved IS NULL""").fetchall()[0][0]
    print(f"\nCounties with unserved households but no urban/rural split (kept at full weight): {no_split}")
    sensitivity(con)
    show(con, "Top 25 by score", f"SELECT score_rank, {COLS} FROM score ORDER BY score_rank LIMIT 25")
    show(con, "Bottom 25 by score (scored counties)",
         f"SELECT score_rank, {COLS} FROM score WHERE score IS NOT NULL ORDER BY score_rank DESC LIMIT 25")
    show(con, "Top 25 by fit (ignores market size)",
         f"SELECT {COLS} FROM score WHERE fit IS NOT NULL ORDER BY fit DESC LIMIT 25")
    known = config()["sanity"]["known_counties"]
    ids = ", ".join(f"'{k}'" for k in known)
    show(con, "Counties you know", f"SELECT score_rank, {COLS} FROM score WHERE county_fips IN ({ids}) ORDER BY score_rank")
    show(con, "Insufficient data", f"SELECT {COLS} FROM score WHERE tier = 'Insufficient data' LIMIT 20")
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
