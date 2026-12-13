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
    cb, oc = make_county_inputs(tmp_path)
    con = duckdb.connect()
    out = tmp_path / "score.parquet"
    score(con, cb, oc, config()).write_parquet(str(out))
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
    assert meta["acs_vintage"] == "2020-2024 5-year" and meta["ookla_quarter"] == "2026 Q3"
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
