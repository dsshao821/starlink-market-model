"""Sanity checks on the v1 score: hard checks that stop with an error, then tables to read by eye.

`make sanity` prints tier counts, the top 25 and bottom 25 counties by score, the known
counties from config, how many counties have Ookla data, and (weekend 5) how much the competition
input moves the ranking and which counties are conversion targets.
"""
import copy
import sys

import duckdb

from smm.paths import PROCESSED, config

COLS = """county_fips, county_name, tier, round(score) AS score, round(unserved_hh) AS market_hh,
          round(unserved_hh_all) AS unserved_all, round(rural_share_unserved, 2) AS rural_share,
          round(fit, 3) AS fit, round(p_need, 2) AS need, round(p_ability, 2) AS pay,
          round(p_headroom, 2) AS headroom, round(p_competition, 2) AS competition,
          round(competitive_pressure, 2) AS pressure, round(median_tile_down_mbps) AS ookla_mbps,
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
               OR least(p_need, p_ability, p_headroom, p_competition) <= 0
               OR greatest(p_need, p_ability, p_headroom, p_competition) > 1)""")[0]
    if bad:
        problems.append(f"{bad} scored counties have a missing or out-of-range input, fit or score")
    tiers = dict(con.execute("SELECT tier, count(*) FROM score GROUP BY 1").fetchall())
    for t in ("Push", "Grow", "Low priority"):
        if not tiers.get(t):
            problems.append(f"no county is in tier {t}")
    if tiers.get("Insufficient data", 0) > 0.02 * n:
        problems.append(f"{tiers['Insufficient data']} of {n} counties lack data (over 2%)")
    # the geometric mean should never rank a county high when need, ability to pay or headroom is at the floor.
    # Competition is left out on purpose: a big, contested metro can still be Push (sanity prints how many).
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


def competition_sensitivity(con: duckdb.DuckDBPyConnection) -> None:
    """Rescore at competition weights 0, the config value and double it, and say what moves.
    Needs the processed inputs of `make score` in data/processed/."""
    from smm.score_v1 import score

    cfg = config()
    w0 = float(cfg["score_v1"]["weights"].get("competition", 0))
    first = next(iter(cfg["sanity"]["known_counties"]))
    paths = [PROCESSED / f for f in ("county_base.parquet", "ookla_county.parquet", "county_competitors.parquet")]
    if not all(p.exists() for p in paths):
        print("\n(competition sensitivity skipped: run `make county ookla-county competitors` first)")
        return
    runs = {}
    for w in sorted({0.0, w0, 2 * w0}):
        c = copy.deepcopy(cfg)
        c["score_v1"]["weights"]["competition"] = w
        rel = score(duckdb.connect(), *paths, c)
        runs[w] = {r[0]: r[1:] for r in rel.select("county_fips, score_rank, tier").fetchall()}
    base = runs[0.0]
    top0 = {f for f, (rk, _) in base.items() if rk is not None and rk <= 25}
    print(f"\nCompetition weight sensitivity (config uses {w0}; other weights unchanged; rank is for {first})")
    print("competition_weight | rank_of_first_known | top25_also_in_top25_at_0 | counties_changing_tier_vs_0")
    for w, run in runs.items():
        top = {f for f, (rk, _) in run.items() if rk is not None and rk <= 25}
        moved = sum(1 for f, (_, t) in run.items() if base[f][1] != t)
        print(f"{w:>18} | {run.get(first, (None,))[0]!s:>19} | {len(top & top0):>24} | {moved}")
    if w0 > 0:
        moves = {}
        for f, (_, t) in runs[w0].items():
            if base[f][1] != t:
                moves[(base[f][1], t)] = moves.get((base[f][1], t), 0) + 1
        print("Tier moves at the config weight vs 0: " +
              (", ".join(f"{a} -> {b}: {n}" for (a, b), n in sorted(moves.items())) or "none"))
    corr = con.execute("""SELECT round(corr(p_need, p_competition), 2) FROM score
                          WHERE tier <> 'Insufficient data'""").fetchall()[0][0]
    print(f"Correlation of the need and competition percentiles: {corr} "
          "(near 1 would mean competition mostly repeats need)")
    at_floor = con.execute(f"""SELECT count(*) FROM score WHERE tier = 'Push'
                               AND p_competition <= {cfg['score_v1']['rank_floor']}""").fetchall()[0][0]
    print(f"Push counties with competition at the floor (the most contested): {at_floor}")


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
    competition_sensitivity(con)
    show(con, "Conversion targets by tier (pre-Starlink satellite share in the top quarter, little cable or fiber)",
         """SELECT tier, count(*) FILTER (WHERE conversion_target) AS conversion_targets,
                   count(*) FILTER (WHERE conversion_target IS NULL) AS unknown, count(*) AS counties,
                   round(sum(satellite_hh_pre_starlink) FILTER (WHERE conversion_target)) AS satellite_hh_2015_2019
            FROM score GROUP BY 1 ORDER BY 3 DESC""")
    show(con, "Largest conversion targets (households on satellite in 2015-2019)",
         f"""SELECT score_rank, county_fips, county_name, tier, round(satellite_hh_pre_starlink) AS sat_hh_2015_19,
                    round(satellite_share_pre_starlink, 3) AS sat_2015_19, round(satellite_share, 3) AS sat_2020_24,
                    round(share_cable_or_fiber_100_20, 2) AS cable_fiber_100_20
             FROM score WHERE conversion_target ORDER BY satellite_hh_pre_starlink DESC LIMIT 15""")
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
