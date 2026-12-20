"""Weekend 2: Ookla filter, tile-to-county assignment and the v1 score, on made-up data."""
import zipfile

import duckdb
import shapefile

from smm.ingest_ookla import filter_us, url_for
from smm.ookla_county import SUMMARY_SQL, assign_tiles, read_counties
from smm.paths import config
from smm.score_v1 import score
from smm.sanity_v1 import hard_checks


def write_competitors(cb_path, overrides: dict | None = None):
    """A county_competitors file for every county in cb_path. Pressure follows terrestrial 100/20
    availability (2 options per home where everyone has 100/20), as it roughly does in the real data;
    overrides maps a FIPS code to its own pressure."""
    out = cb_path.parent / (cb_path.stem + "_competitors.parquet")
    con = duckdb.connect()
    con.execute(f"""CREATE TABLE cc AS SELECT county_fips, 2 * share_terrestrial_100_20 AS competitive_pressure,
                    share_terrestrial_100_20 AS share_cable_100_20, 0.0 AS share_fiber_100_20,
                    share_terrestrial_100_20 / 1.5 AS share_fixed_wireless_100_20,
                    share_terrestrial_100_20 AS share_cable_or_fiber_100_20,
                    2 AS terrestrial_providers, 1 AS wireless_carrier_providers,
                    satellite_share AS satellite_share_pre_starlink,
                    households * satellite_share AS satellite_hh_pre_starlink,
                    percent_rank() OVER (ORDER BY satellite_share) AS satellite_pre_starlink_pct,
                    satellite_share >= 0.04 AND share_terrestrial_100_20 < 0.5 AS conversion_target
                    FROM read_parquet('{cb_path}')""")
    for fips, pressure in (overrides or {}).items():
        con.execute("UPDATE cc SET competitive_pressure = ? WHERE county_fips = ?", [pressure, fips])
    con.execute(f"COPY cc TO '{out}' (FORMAT parquet)")
    return out


def test_url_for_quarter():
    assert url_for(2026, 3).endswith("year=2026/quarter=3/2026-07-01_performance_fixed_tiles.parquet")
    assert "2025-01-01" in url_for(2025, 1)


def write_tiles(path, rows):
    con = duckdb.connect()
    con.execute("""CREATE TABLE t (quadkey VARCHAR, tile VARCHAR, tile_x DOUBLE, tile_y DOUBLE, avg_d_kbps BIGINT,
                   avg_u_kbps BIGINT, avg_lat_ms BIGINT, tests BIGINT, devices BIGINT)""")
    con.executemany("INSERT INTO t VALUES (?, '', ?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")


def test_filter_us_keeps_us_boxes(tmp_path):
    src, out = tmp_path / "global.parquet", tmp_path / "us.parquet"
    write_tiles(src, [
        ("la", -118.24, 34.05, 300000, 30000, 10, 50, 20),
        ("honolulu", -157.86, 21.31, 200000, 20000, 15, 10, 5),
        ("san_juan", -66.1, 18.45, 90000, 10000, 20, 5, 2),
        ("adak", -176.6, 51.88, 20000, 3000, 40, 2, 1),
        ("london", -0.12, 51.5, 100000, 10000, 10, 99, 50),
        ("no_tests", -100.0, 40.0, 1000, 100, 50, 0, 0),
    ])
    n, tests = filter_us(duckdb.connect(), src, out, config()["ookla"]["us_boxes"])
    kept = {r[0] for r in duckdb.sql(f"SELECT quadkey FROM read_parquet('{out}')").fetchall()}
    assert kept == {"la", "honolulu", "san_juan", "adak"} and (n, tests) == (4, 67)


def write_counties(tmp_path):
    """Two unit squares side by side, A = 06001 and B = 06003, zipped like the Census file."""
    base = tmp_path / "counties"
    with shapefile.Writer(str(base), shapeType=shapefile.POLYGON) as w:
        w.field("GEOID", "C", size=5)
        w.field("NAME", "C", size=20)
        w.poly([[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]])
        w.record("06001", "A")
        w.poly([[[1, 0], [1, 1], [2, 1], [2, 0], [1, 0]]])
        w.record("06003", "B")
    zp = tmp_path / "counties.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        for ext in ("shp", "shx", "dbf"):
            zf.write(f"{base}.{ext}", f"counties.{ext}")
    return zp


def test_assign_tiles_and_summary(tmp_path):
    geoids, names, geoms = read_counties(write_counties(tmp_path))
    assert geoids == ["06001", "06003"] and names == ["A", "B"]
    tiles = tmp_path / "tiles.parquet"
    write_tiles(tiles, [
        ("a1", 0.25, 0.5, 50000, 5000, 40, 10, 3),     # slow, in A
        ("a2", 0.75, 0.5, 300000, 30000, 10, 30, 9),   # fast, in A
        ("edge", 1.0, 0.5, 100000, 20000, 20, 4, 1),   # on the shared border: counted once
        ("b1", 1.5, 0.5, 200000, 25000, 15, 6, 2),
        ("sea", 5.0, 5.0, 100000, 10000, 10, 8, 2),    # outside every county
    ])
    con = duckdb.connect()
    s = assign_tiles(con, tiles, geoids, geoms)
    assert (s["tiles"], s["tiles_in_county"], s["tests"], s["tests_in_county"]) == (5, 4, 58, 50)
    assert s["counties_without_tiles"] == []
    rows = {r[0]: r for r in con.sql(SUMMARY_SQL).fetchall()}
    assert sum(r[1] for r in rows.values()) == 4          # each in-county tile exactly once
    a = rows["06001"]
    # the border tile goes to whichever county the index finds first
    if a[2] == 44:
        assert round(a[4]) == 100 and round(a[8], 4) == round(10 / 44, 4)   # median Mbps, share below 100/20
    else:
        assert a[2] == 40 and round(a[4]) == 175 and a[8] == 0.25


def make_county_inputs(tmp_path):
    """Ten counties chosen so the expected order is easy to reason about."""
    con = duckdb.connect()
    # fips, name, households, income, satellite share, terrestrial 100/20 share
    cb = [
        ("01001", "Big rural, decent income", 50000, 72000, 0.02, 0.40),
        ("01003", "Big rural, poor", 50000, 30000, 0.02, 0.40),           # under the income floor
        ("01005", "Small rural, decent income", 3000, 70000, 0.02, 0.35),
        ("01007", "Saturated satellite", 40000, 75000, 0.30, 0.45),
        ("01009", "Metro, well served", 900000, 90000, 0.01, 0.99),
        ("01011", "Suburb", 120000, 95000, 0.01, 0.95),
        ("01013", "Mid town", 20000, 60000, 0.03, 0.80),
        ("01015", "Mid rural", 15000, 55000, 0.04, 0.60),
        ("01017", "No income reported", 2000, None, 0.05, 0.50),
        ("01019", "No Ookla tiles", 8000, 65000, 0.03, 0.55),
    ]
    # no urban/rural split for these, so each keeps its full unserved count
    cb = [row + (None, None) for row in cb]
    con.execute("""CREATE TABLE cb (county_fips VARCHAR, county_name VARCHAR, households DOUBLE, median_hh_income DOUBLE,
                   satellite_share DOUBLE, share_terrestrial_100_20 DOUBLE,
                   fcc_unserved_urban DOUBLE, fcc_unserved_rural DOUBLE)""")
    con.executemany("INSERT INTO cb VALUES (?, ?, ?, ?, ?, ?, ?, ?)", cb)
    con.execute(f"COPY cb TO '{tmp_path / 'cb.parquet'}' (FORMAT parquet)")
    # fips, median tile download Mbps, tests
    ook = [("01001", 40, 900), ("01003", 35, 400), ("01005", 30, 60), ("01007", 50, 700), ("01009", 400, 99000),
           ("01011", 350, 20000), ("01013", 150, 2000), ("01015", 90, 900), ("01017", 60, 50), ("01019", 999, 5)]
    con.execute("""CREATE TABLE oc (county_fips VARCHAR, median_tile_down_mbps DOUBLE,
                   share_tests_below_100_20 DOUBLE, ookla_tests BIGINT)""")
    con.executemany("INSERT INTO oc VALUES (?, ?, 0.5, ?)", ook)
    con.execute(f"COPY oc TO '{tmp_path / 'oc.parquet'}' (FORMAT parquet)")
    # the saturated-satellite county is also a contested one (more options than its 100/20 share suggests)
    return tmp_path / "cb.parquet", tmp_path / "oc.parquet", write_competitors(tmp_path / "cb.parquet", {"01007": 1.6})


def test_score_v1(tmp_path):
    cb, oc, cc = make_county_inputs(tmp_path)
    con = duckdb.connect()
    rel = score(con, cb, oc, cc, config())
    cols = rel.columns
    rows = {r[0]: dict(zip(cols, r)) for r in rel.fetchall()}
    assert len(rows) == 10

    assert rows["01017"]["tier"] == "Insufficient data" and rows["01017"]["score"] is None
    scored = [r for r in rows.values() if r["score"] is not None]
    assert all(0 < r["fit"] <= 1 for r in scored)

    # the best mix of need, income and headroom with a big market comes first and is Push
    assert rows["01001"]["score_rank"] == 1 and rows["01001"]["tier"] == "Push"
    # same need and size but under the income floor: ranks below it, not Push
    assert rows["01003"]["fit"] < rows["01001"]["fit"] and rows["01003"]["tier"] != "Push"
    # high satellite share drags fit down despite need and income (geometric mean)
    assert rows["01007"]["fit"] < rows["01001"]["fit"]
    # a small market with the best fit still reaches Grow (the plan's "good fit, smaller market")
    assert rows["01005"]["fit_pct"] == 1.0 and rows["01005"]["tier"] == "Grow"
    # a 99%-served metro is Low priority even with 900,000 households: its unserved count is small
    assert rows["01009"]["tier"] == "Low priority"
    # every scored county follows the tier rules in config
    for r in scored:
        assert r["tier"] == expected_tier(r, config()), r["county_name"]
    # too few Ookla tests: need comes from the FCC input alone, so the 999 Mbps tiles are ignored
    assert rows["01019"]["has_ookla"] is False

    con.register("score", rel)
    # 1 of 10 made-up counties lacks income, which trips the 2% rule and nothing else
    assert hard_checks(con) == ["1 of 10 counties lack data (over 2%)"]


def expected_tier(r: dict, cfg: dict) -> str:
    """The tier rules in plain Python, to check the SQL against."""
    t = cfg["tiers"]
    if r["median_hh_income"] < cfg["score_v1"]["income_floor_usd"]:
        return "Low priority"
    if r["score_pct"] >= t["push_min_score_pct"] and r["fit_pct"] >= t["push_min_fit_pct"]:
        return "Push"
    if r["score_pct"] >= t["grow_min_score_pct"] and r["fit_pct"] >= t["grow_min_fit_pct"]:
        return "Grow"
    if r["fit_pct"] >= t["grow_any_size_fit_pct"]:
        return "Grow"
    return "Low priority"


def test_big_market_with_weak_fit_is_not_grow(tmp_path):
    """The largest unserved count can't carry a bottom-quarter fit into Grow."""
    cb, oc, _ = make_county_inputs(tmp_path)
    con = duckdb.connect()
    # households, income, satellite share, terrestrial 100/20: 150,000 unserved, the most of any county,
    # but the highest satellite share, fast Ookla tiles and an income just above the floor
    con.execute(f"""COPY (SELECT * FROM read_parquet('{cb}') UNION ALL
                   SELECT '01021', 'Huge, saturated', 300000, 41000, 0.40, 0.50, NULL, NULL) TO '{tmp_path / "cb2.parquet"}'""")
    con.execute(f"""COPY (SELECT * FROM read_parquet('{oc}') UNION ALL
                   SELECT '01021', 380, 0.5, 50000) TO '{tmp_path / "oc2.parquet"}'""")
    cc2 = write_competitors(tmp_path / "cb2.parquet")
    rows = {r[0]: dict(zip(rel.columns, r)) for rel in [score(con, tmp_path / "cb2.parquet", tmp_path / "oc2.parquet",
                                                                cc2, config())] for r in rel.fetchall()}
    big = rows["01021"]
    assert big["p_market"] == 1.0 and big["score_pct"] >= 0.5     # biggest market, top-half score
    assert big["fit_pct"] < 0.25 and big["tier"] == "Low priority"


def test_urban_unserved_households_are_discounted(tmp_path):
    """Two counties alike in every input except where their unserved households are."""
    cb, oc, _ = make_county_inputs(tmp_path)
    con = duckdb.connect()
    # 30,000 households, 60% served: 12,000 unserved. One county's are all urban, the other's all rural,
    # and a third has no urban/rural rows at all.
    con.execute(f"""COPY (SELECT * FROM read_parquet('{cb}') UNION ALL
                   SELECT '01031', 'All urban gap', 30000, 70000, 0.02, 0.60, 15000.0, 0.0 UNION ALL
                   SELECT '01033', 'All rural gap', 30000, 70000, 0.02, 0.60, 0.0, 15000.0 UNION ALL
                   SELECT '01035', 'No split', 30000, 70000, 0.02, 0.60, NULL, NULL)
                   TO '{tmp_path / "cb3.parquet"}'""")
    con.execute(f"""COPY (SELECT * FROM read_parquet('{oc}') UNION ALL
                   SELECT '01031', 100, 0.5, 900 UNION ALL SELECT '01033', 100, 0.5, 900
                   UNION ALL SELECT '01035', 100, 0.5, 900) TO '{tmp_path / "oc3.parquet"}'""")
    cfg = config()
    rel = score(con, tmp_path / "cb3.parquet", tmp_path / "oc3.parquet", write_competitors(tmp_path / "cb3.parquet"), cfg)
    rows = {r[0]: dict(zip(rel.columns, r)) for r in rel.fetchall()}
    urban, rural, plain = rows["01031"], rows["01033"], rows["01035"]
    w = cfg["score_v1"]["urban_weight"]
    assert urban["unserved_hh_all"] == rural["unserved_hh_all"] == 12000
    assert rural["unserved_hh"] == 12000 and rural["rural_share_unserved"] == 1.0
    assert abs(urban["unserved_hh"] - 12000 * w) < 1e-6 and urban["rural_share_unserved"] == 0.0
    assert plain["unserved_hh"] == 12000 and plain["rural_share_unserved"] is None   # no split: full weight
    assert abs(urban["fit"] - rural["fit"]) < 1e-9                                   # same inputs, same fit
    assert abs(urban["score"] - w * rural["score"]) < 1e-6
    assert rural["score_rank"] < urban["score_rank"]


def test_competition_lowers_fit_where_options_are_many(tmp_path):
    """Two counties alike in every input but competitive pressure: the contested one has the lower fit,
    and with the competition weight at 0 they tie again."""
    cb, oc, _ = make_county_inputs(tmp_path)
    con = duckdb.connect()
    con.execute(f"""COPY (SELECT * FROM read_parquet('{cb}') UNION ALL
                   SELECT '01041', 'Quiet', 30000, 70000, 0.02, 0.60, NULL, NULL UNION ALL
                   SELECT '01043', 'Contested', 30000, 70000, 0.02, 0.60, NULL, NULL)
                   TO '{tmp_path / "cb4.parquet"}'""")
    con.execute(f"""COPY (SELECT * FROM read_parquet('{oc}') UNION ALL
                   SELECT '01041', 100, 0.5, 900 UNION ALL SELECT '01043', 100, 0.5, 900)
                   TO '{tmp_path / "oc4.parquet"}'""")
    cc = write_competitors(tmp_path / "cb4.parquet", {"01041": 0.1, "01043": 2.4})
    cfg = config()
    rows = {r[0]: dict(zip(rel.columns, r)) for rel in [score(con, tmp_path / "cb4.parquet", tmp_path / "oc4.parquet",
                                                                cc, cfg)] for r in rel.fetchall()}
    quiet, contested = rows["01041"], rows["01043"]
    assert quiet["p_competition"] > contested["p_competition"]
    assert contested["p_competition"] == cfg["score_v1"]["rank_floor"]       # the most contested county
    assert quiet["fit"] > contested["fit"] and quiet["score_rank"] < contested["score_rank"]
    # the input passes through the score with the flag and the raw values
    assert contested["competitive_pressure"] == 2.4 and quiet["conversion_target"] is not None

    import copy
    cfg0 = copy.deepcopy(cfg)
    cfg0["score_v1"]["weights"]["competition"] = 0
    rows0 = {r[0]: dict(zip(rel.columns, r)) for rel in [score(con, tmp_path / "cb4.parquet", tmp_path / "oc4.parquet",
                                                                 cc, cfg0)] for r in rel.fetchall()}
    assert abs(rows0["01041"]["fit"] - rows0["01043"]["fit"]) < 1e-12


def test_missing_competitor_row_is_insufficient_data(tmp_path):
    cb, oc, _ = make_county_inputs(tmp_path)
    con = duckdb.connect()
    cc = write_competitors(cb)
    con.execute(f"COPY (SELECT * FROM read_parquet('{cc}') WHERE county_fips <> '01013') TO '{tmp_path / 'cc5.parquet'}'")
    rel = score(con, cb, oc, tmp_path / "cc5.parquet", config())
    rows = {r[0]: dict(zip(rel.columns, r)) for r in rel.fetchall()}
    assert rows["01013"]["tier"] == "Insufficient data" and rows["01013"]["score"] is None


def test_sanity_prints_competition_sensitivity(tmp_path, monkeypatch, capsys):
    import shutil

    import pytest

    from smm import sanity_v1

    cb, oc, cc = make_county_inputs(tmp_path)
    proc = tmp_path / "processed"
    proc.mkdir()
    for src, name in ((cb, "county_base"), (oc, "ookla_county"), (cc, "county_competitors")):
        shutil.copy(src, proc / f"{name}.parquet")
    score(duckdb.connect(), cb, oc, cc, config()).write_parquet(str(proc / "county_score_v1.parquet"))
    monkeypatch.setattr(sanity_v1, "PROCESSED", proc)
    with pytest.raises(SystemExit):          # the made-up data trips the 2% missing-data rule on purpose
        sanity_v1.main()
    out = capsys.readouterr().out
    assert "Competition weight sensitivity" in out and "Tier moves at the config weight vs 0" in out
    assert "Correlation of the need and competition percentiles" in out
    assert "Largest conversion targets" in out and "Saturated satellite" in out
