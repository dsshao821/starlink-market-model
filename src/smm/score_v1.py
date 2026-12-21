"""v1 county score and tiers -> data/processed/county_score_v1.parquet.

Inputs, each turned into a percentile rank (0 to 1) across counties so units don't matter:
- need: share of locations without terrestrial 100/20 (FCC), blended with a low median
  Ookla fixed download speed where the county has enough tests
- ability to pay: median household income, cut by a factor below an income floor
- headroom: low satellite subscription share (ACS B28002); high share = already penetrated
- competition (weekend 5): low competitive pressure, i.e. few terrestrial 100/20 options per home,
  with fixed wireless counted extra (smm.competitors)
- market size: households without terrestrial 100/20 (a count), with urban households
  weighted by score_v1.urban_weight and rural ones at full weight

fit = weighted geometric mean of need, ability to pay, headroom and competition, so one strong input can't
hide a weak one. score = market size x fit.

Tiers: Low priority where income is under the floor. Otherwise Push for a top-quarter score
with a top-half fit; Grow for a top-half score with fit out of the bottom quarter, or for a
top-quarter fit at any size (good fit, smaller market); Low priority for the rest. Score tracks
market size closely, which is why Grow also needs fit. Hold waits for the capacity model (weekend 7).
"""
import duckdb

from smm.paths import PROCESSED, SQL, config


def score_sql(cfg: dict) -> str:
    s, t = cfg["score_v1"], cfg["tiers"]
    w, blend = s["weights"], s["need_blend"]
    if abs(blend["fcc_gap"] + blend["ookla_slow"] - 1) > 1e-9:
        raise SystemExit("score_v1.need_blend must add up to 1")
    if min(float(v) for v in w.values()) < 0 or sum(float(v) for v in w.values()) <= 0:
        raise SystemExit("score_v1.weights must be zero or more and not all zero")
    if not 0 <= s["urban_weight"] <= 1:
        raise SystemExit("score_v1.urban_weight must be between 0 and 1")
    return (SQL / "score_v1.sql").read_text().format(
        min_tests=int(cfg["ookla"]["min_tests"]),
        floor=float(s["rank_floor"]),
        w_fcc=float(blend["fcc_gap"]), w_ookla=float(blend["ookla_slow"]),
        urban_weight=float(s["urban_weight"]),
        income_floor=float(s["income_floor_usd"]), income_factor=float(s["income_floor_factor"]),
        w_need=float(w["need"]), w_ability=float(w["ability_to_pay"]), w_headroom=float(w["headroom"]),
        w_competition=float(w.get("competition", 0)),
        push_score=float(t["push_min_score_pct"]), push_fit=float(t["push_min_fit_pct"]),
        grow_score=float(t["grow_min_score_pct"]), grow_fit=float(t["grow_min_fit_pct"]),
        grow_any_fit=float(t["grow_any_size_fit_pct"]),
    )


def score(con: duckdb.DuckDBPyConnection, county_base, ookla_county, county_competitors,
          cfg: dict) -> duckdb.DuckDBPyRelation:
    con.execute(f"CREATE OR REPLACE VIEW county_base AS SELECT * FROM read_parquet('{county_base}')")
    con.execute(f"CREATE OR REPLACE VIEW ookla_county AS SELECT * FROM read_parquet('{ookla_county}')")
    con.execute(f"CREATE OR REPLACE VIEW county_competitors AS SELECT * FROM read_parquet('{county_competitors}')")
    return con.sql(score_sql(cfg))


def main() -> None:
    comp = PROCESSED / "county_competitors.parquet"
    if not comp.exists():
        raise SystemExit(f"{comp.name} is missing; run `make competitors` first")
    con = duckdb.connect()
    rel = score(con, PROCESSED / "county_base.parquet", PROCESSED / "ookla_county.parquet", comp, config())
    out = PROCESSED / "county_score_v1.parquet"
    rel.write_parquet(str(out))
    rows = con.execute(
        f"SELECT tier, count(*) FROM read_parquet('{out}') GROUP BY 1 ORDER BY 2 DESC"
    ).fetchall()
    print(f"Wrote {out}")
    for tier, n in rows:
        print(f"  {tier:>17}: {n}")


if __name__ == "__main__":
    main()
