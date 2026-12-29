"""Weekend 3: the site export, on the made-up counties from the weekend 2 tests."""
import csv
import datetime as dt
import json
import zipfile

import duckdb
import shapefile

from smm.export_site import export, reason, standing
from smm.paths import config
from smm.score_v1 import score
from test_weekend2 import make_county_inputs


def write_shapes(tmp_path, fips_list):
    """One square per county in a row, plus a territory square that has no score."""
    base = tmp_path / "shapes"
    with shapefile.Writer(str(base), shapeType=shapefile.POLYGON) as w:
        w.field("GEOID", "C", size=5)
        w.field("NAME", "C", size=20)
        for i, fips in enumerate([*fips_list, "66010"]):
            x = -100 + i
            # a wiggly edge, so simplification has points to drop
            ring = [[x, 40], [x, 41], [x + 0.5, 41.0001], [x + 1, 41], [x + 1, 40], [x, 40]]
            w.poly([ring])
            w.record(fips, f"County {fips}")
    zp = tmp_path / "shapes.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        for ext in ("shp", "shx", "dbf"):
            zf.write(f"{base}.{ext}", f"shapes.{ext}")
    return zp


def scored_parquet(tmp_path):
    cb, oc, cc = make_county_inputs(tmp_path)
    con = duckdb.connect()
    out = tmp_path / "score.parquet"
    score(con, cb, oc, cc, config()).write_parquet(str(out))
    return out


def test_standing():
    assert standing(0.92) == "top 8%" and standing(0.3) == "bottom 30%"
    assert standing(1.0) == "top 1%" and standing(0.0) == "bottom 1%" and standing(0.5) == "top 50%"


def test_export_files(tmp_path):
    sp = scored_parquet(tmp_path)
    fips = [r[0] for r in duckdb.sql(f"SELECT county_fips FROM read_parquet('{sp}')").fetchall()]
    out = tmp_path / "site"
    s = export(sp, write_shapes(tmp_path, fips), config(), dt.date(2026, 12, 13),
               county_csv=out / "c.csv", meta_csv=out / "m.csv", geojson=out / "g.geojson")
    assert s["counties"] == 10 and s["shapes"] == 10 and s["no_shape"] == []

    rows = list(csv.DictReader(open(out / "c.csv")))
    by = {r["county_fips"]: r for r in rows}
    # FIPS codes keep their leading zero, and rows come in score order with unscored counties last
    assert set(by) == set(fips) and all(len(f) == 5 for f in by)
    assert rows[0]["score_rank"] == "1" and rows[0]["county_fips"] == "01001"
    assert rows[-1]["tier"] == "Insufficient data" and rows[-1]["score_rank"] == ""
    assert by["01001"]["state"] == "AL" and by["01001"]["tier"] == "Push"
    # market size (urban-weighted) and the plain unserved count are both there, as whole numbers
    assert by["01001"]["market_hh"] == by["01001"]["unserved_hh"] == "30000"
    assert by["01003"]["reason"].endswith("Median income is under $40,000, so it is Low priority.")
    assert by["01017"]["reason"] == "Not scored: missing income."

    meta = list(csv.DictReader(open(out / "m.csv")))[0]
    assert meta["built_on"] == "2026-12-13" and meta["counties"] == "10" and meta["scored"] == "9"
    acs, ookla = config()["acs"]["vintage"], config()["ookla"]
    assert meta["acs_vintage"] == f"{acs - 4}-{acs} 5-year" and meta["ookla_quarter"] == f"{ookla['year']} Q{ookla['quarter']}"
    tiers = int(meta["push"]) + int(meta["grow"]) + int(meta["low_priority"]) + int(meta["insufficient"])
    assert tiers == 10

    gj = json.loads((out / "g.geojson").read_text())
    feats = {f["properties"]["county_fips"]: f for f in gj["features"]}
    assert "66010" not in feats                                   # no score, so not on the map
    ring = feats["01001"]["geometry"]["coordinates"][0]
    assert len(ring) == 5                                         # the wiggle was simplified away
    assert all(round(c, 3) == c for pt in ring for c in pt)       # rounded coordinates


def test_reason_names_strongest_and_weakest():
    row = {"tier": "Grow", "p_need": 0.95, "p_ability": 0.4, "p_headroom": 0.7, "median_hh_income": 60000}
    assert reason(row, 40000) == "Strongest input: need (top 5% of counties). Weakest: ability to pay (bottom 40%)."


def test_sample_matches_export_columns():
    from smm import site_sample
    from smm.export_site import COLUMNS

    rows = site_sample.sample_rows()
    assert len(rows) == site_sample.N
    assert {r["tier"] for r in rows} >= {"Push", "Insufficient data"}
    assert site_sample.FIELDS[: len(COLUMNS)] == [out for out, _ in COLUMNS.values()]
    gj = site_sample.grid_geojson(rows)
    assert len(gj["features"]) == len(rows)


def test_export_competitor_columns_and_providers(tmp_path):
    sp = scored_parquet(tmp_path)
    fips = [r[0] for r in duckdb.sql(f"SELECT county_fips FROM read_parquet('{sp}')").fetchall()]
    con = duckdb.connect()
    # 12 terrestrial providers and 2 satellite ones in 01001, one provider in a county the score doesn't have
    rows = [("01001", f"Wired {i:02d}", "terrestrial", i == 3, 0.9 - i * 0.05) for i in range(12)]
    rows += [("01001", "Starlink", "starlink", False, 0.99), ("01001", "HughesNet", "gso_satellite", False, 1.0),
             ("66010", "Island Net", "terrestrial", False, 0.5)]
    con.execute("CREATE TABLE p (county_fips VARCHAR, provider VARCHAR, kind VARCHAR, wireless_carrier BOOLEAN, "
                "coverage DOUBLE, provider_ids BIGINT)")
    con.executemany("INSERT INTO p VALUES (?, ?, ?, ?, ?, 1)", rows)
    con.execute(f"COPY p TO '{tmp_path / 'prov.parquet'}' (FORMAT parquet)")
    out = tmp_path / "site"
    cfg = config()
    s = export(sp, write_shapes(tmp_path, fips), cfg, dt.date(2026, 12, 20), county_csv=out / "c.csv",
               meta_csv=out / "m.csv", geojson=out / "g.geojson", providers_path=tmp_path / "prov.parquet",
               providers_csv=out / "p.csv")
    prov = list(csv.DictReader(open(out / "p.csv")))
    per = cfg["competition"]["providers_per_county"]
    assert s["provider_rows"] == len(prov) == per + 2                    # largest terrestrial ones + satellite
    assert prov[0]["provider"] == "Wired 00" and {p["county_fips"] for p in prov} == {"01001"}
    assert {p["kind"] for p in prov[per:]} == {"starlink", "gso_satellite"}
    assert "Wired 11" not in {p["provider"] for p in prov}

    by = {r["county_fips"]: r for r in csv.DictReader(open(out / "c.csv"))}
    assert by["01001"]["p_competition"] and by["01001"]["competitive_pressure"] == "0.8"
    assert by["01017"]["p_competition"] == ""                             # not scored
    targets = [f for f, r in by.items() if r["conversion_target"] == "True"]
    assert targets and all(by[f]["reason"].endswith("few can get cable or fiber at 100/20.") for f in targets)
    meta = list(csv.DictReader(open(out / "m.csv")))[0]
    assert meta["w_competition"] == "0.15" and meta["pre_starlink_acs"] == "2015-2019 5-year"
    assert meta["conversion_targets"] == str(len(targets))


def test_reason_can_name_competition():
    row = {"tier": "Grow", "p_need": 0.6, "p_ability": 0.5, "p_headroom": 0.7, "p_competition": 0.02,
           "median_hh_income": 60000, "conversion_target": False}
    assert reason(row, 40000).endswith("Weakest: competition (bottom 2%).")


def test_export_with_the_capacity_model(tmp_path):
    """Weekend 7: Hold replaces Push or Grow, the hexes are written and build_info carries the assumptions."""
    import copy

    import pytest

    sp = scored_parquet(tmp_path)
    tiers = dict(duckdb.sql(f"SELECT county_fips, tier FROM read_parquet('{sp}')").fetchall())
    held = next(f for f, t in tiers.items() if t in ("Push", "Grow"))
    closing = next(f for f, t in tiers.items() if t == "Low priority")
    con = duckdb.connect()
    con.execute("""CREATE TABLE c (county_fips VARCHAR, state VARCHAR, tier_v1 VARCHAR, tier VARCHAR, hold_share DOUBLE,
                   hexes INT, hold_hexes INT, unserved_locations INT, bead_terrestrial INT, bead_fiber INT,
                   bead_spacex INT, bead_amazon_leo INT, bead_terrestrial_unserved INT, bead_terrestrial_share DOUBLE,
                   window_closing BOOLEAN)""")
    # the Low priority county has 75 terrestrial awards, 15 of them at homes the map already lists as served
    con.execute("INSERT INTO c VALUES (?, 'AL', ?, 'Hold', 0.8, 2, 1, 500, 0, 0, 40, 0, 0, 0.0, false), "
                "(?, 'AL', 'Low priority', 'Low priority', 1.0, 1, 1, 100, 75, 60, 0, 0, 60, 0.6, true)",
                [held, tiers[held], closing])
    con.execute(f"COPY c TO '{tmp_path / 'cap.parquet'}' (FORMAT parquet)")
    con.execute(f"""COPY (SELECT '85264003fffffff' AS h3, '{held}' AS county_fips, 'AL' AS state, 33.123456 AS lat,
                    -86.5 AS lon, 0.91 AS lat_factor, 1.0 AS area_scale, 600 AS residential, 500 AS unserved,
                    100 AS served, 600 AS starlink_listed, 0 AS bead_terrestrial, 0 AS bead_terrestrial_unserved,
                    0 AS bead_fiber, 40 AS bead_spacex, 0 AS bead_amazon_leo) TO '{tmp_path / 'hex.parquet'}' (FORMAT parquet)""")
    meta = {"states": ["AL"], "h3_resolution": 5, "celestrak_snapshot": "2026-12-22", "footprint_deg": 8.45,
            "shells": [{"inclination": 53.1, "satellites": 4400}],
            "bead": {"AL": {"awards": 120, "matched": 100, "spacex": 40, "spacex_matched": 40}}}
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    cfg = copy.deepcopy(config())
    cfg["capacity"]["states"] = ["AL"]
    out = tmp_path / "site"
    fips = list(tiers)
    s = export(sp, write_shapes(tmp_path, fips), cfg, dt.date(2026, 12, 22), county_csv=out / "c.csv",
               meta_csv=out / "m.csv", geojson=out / "g.geojson", hex_csv=out / "h.csv",
               capacity_paths=(tmp_path / "cap.parquet", tmp_path / "hex.parquet", tmp_path / "meta.json"))
    assert s["hold"] == 1 and s["hexes"] == 1
    by = {r["county_fips"]: r for r in csv.DictReader(open(out / "c.csv"))}
    assert by[held]["tier"] == "Hold" and by[held]["tier_v1"] == tiers[held] and by[held]["capacity_modelled"] == "True"
    assert "Hold: 80% of its homes" in by[held]["reason"]
    assert by[closing]["tier"] == "Low priority" and "Window closing: BEAD will bring" in by[closing]["reason"]
    assert "to 60% of its unserved homes" in by[closing]["reason"]
    assert (by[closing]["bead_terrestrial"], by[closing]["bead_terrestrial_unserved"]) == ("75", "60")
    other = next(f for f in fips if f not in (held, closing))
    assert by[other]["capacity_modelled"] == "False" and by[other]["hold_share"] == ""
    hexes = list(csv.DictReader(open(out / "h.csv")))
    assert hexes[0]["lat"] == "33.1235" and hexes[0]["county_fips"] == held
    m = list(csv.DictReader(open(out / "m.csv")))[0]
    assert (m["hold"], m["capacity_states"], m["ceiling_subscribers_per_cell"], m["window_closing"]) == ("1", "AL", "114", "1")
    assert m["bead_award_locations"] == "120" and m["celestrak_snapshot"] == "2026-12-22"

    # a capacity build made from an older score is refused
    con.execute(f"COPY (SELECT * REPLACE ('Grow' AS tier_v1) FROM c WHERE county_fips = '{closing}') "
                f"TO '{tmp_path / 'stale.parquet'}' (FORMAT parquet)")
    with pytest.raises(SystemExit, match="Rerun `make capacity`"):
        export(sp, write_shapes(tmp_path, fips), cfg, dt.date(2026, 12, 22), county_csv=out / "c.csv",
               meta_csv=out / "m.csv", geojson=out / "g.geojson", hex_csv=out / "h.csv",
               capacity_paths=(tmp_path / "stale.parquet", tmp_path / "hex.parquet", tmp_path / "meta.json"))


def test_export_refuses_a_bead_share_over_100_percent(tmp_path):
    """A share of unserved homes over 1 means awards at served homes were counted: stop before the site shows it."""
    import pytest

    sp = scored_parquet(tmp_path)
    tiers = dict(duckdb.sql(f"SELECT county_fips, tier FROM read_parquet('{sp}')").fetchall())
    fips = next(f for f, t in tiers.items() if t == "Low priority")
    con = duckdb.connect()
    con.execute(f"""COPY (SELECT '{fips}' AS county_fips, 'AL' AS state, 'Low priority' AS tier_v1,
                    'Low priority' AS tier, 0.0 AS hold_share, 1 AS hexes, 0 AS hold_hexes, 100 AS unserved_locations,
                    142 AS bead_terrestrial, 0 AS bead_fiber, 0 AS bead_spacex, 0 AS bead_amazon_leo,
                    142 AS bead_terrestrial_unserved, 1.42 AS bead_terrestrial_share, true AS window_closing)
                    TO '{tmp_path / 'cap.parquet'}' (FORMAT parquet)""")
    con.execute(f"""COPY (SELECT '85264003fffffff' AS h3, '{fips}' AS county_fips, 'AL' AS state, 33.1 AS lat,
                    -86.5 AS lon, 0.91 AS lat_factor, 1.0 AS area_scale, 600 AS residential, 100 AS unserved,
                    500 AS served, 600 AS starlink_listed, 142 AS bead_terrestrial, 142 AS bead_terrestrial_unserved,
                    0 AS bead_fiber, 0 AS bead_spacex, 0 AS bead_amazon_leo) TO '{tmp_path / 'hex.parquet'}' (FORMAT parquet)""")
    meta = {"states": ["AL"], "h3_resolution": 5, "celestrak_snapshot": "2026-12-22", "footprint_deg": 8.45,
            "shells": [{"inclination": 53.1, "satellites": 4400}],
            "bead": {"AL": {"awards": 142, "matched": 142, "spacex": 0, "spacex_matched": 0}}}
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    import copy
    cfg = copy.deepcopy(config())
    cfg["capacity"]["states"] = ["AL"]
    out = tmp_path / "site"
    with pytest.raises(SystemExit, match="outside 0 to 1"):
        export(sp, write_shapes(tmp_path, list(tiers)), cfg, dt.date(2026, 12, 22), county_csv=out / "c.csv",
               meta_csv=out / "m.csv", geojson=out / "g.geojson", hex_csv=out / "h.csv",
               capacity_paths=(tmp_path / "cap.parquet", tmp_path / "hex.parquet", tmp_path / "meta.json"))
