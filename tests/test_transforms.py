"""Runs on small made-up fixtures, so it needs no downloads or API key."""
from pathlib import Path

import duckdb

from smm.build_county_base import build
from smm.check_starlink_coverage import coverage_stats
from smm.ingest_acs import to_parquet
from smm.load_fcc import register, starlink_provider_ids

FIX = Path(__file__).parent / "fixtures"
CFG = {
    "fcc": {
        "geography_type_county": "County",
        "residential_code": "R",
        "terrestrial_technology_label": "Any Terrestrial",
    }
}
ACS_ROWS = [
    ["NAME", "B19013_001E", "B28002_001E", "B28002_002E", "B28002_009E", "B28002_010E", "B28002_013E", "state", "county"],
    ["Los Angeles County, California", "87760", "3400000", "3100000", "60000", "20000", "200000", "06", "037"],
    ["Yukon-Koyukuk Census Area, Alaska", "-666666666", "2000", "1300", "400", "300", "600", "02", "290"],
]


def test_acs_parquet_and_join(tmp_path):
    acs = tmp_path / "acs.parquet"
    assert to_parquet(ACS_ROWS, acs) == 2
    con = duckdb.connect()
    register(con, FIX)
    rows = {r[0]: r for r in build(con, acs, CFG).fetchall()}
    la, yk = rows["06037"], rows["02290"]
    assert yk[3] is None  # Census "-666666666" becomes null income
    assert round(yk[4], 2) == 0.20  # satellite share
    assert round(la[7], 2) == 0.97 and round(yk[7], 2) == 0.12  # terrestrial 100/20


def test_starlink_detection_and_coverage():
    con = duckdb.connect()
    register(con, FIX)
    ids = starlink_provider_ids(con)
    assert ids == ["430076"]
    s = coverage_stats(con, ids, "County")
    assert s["counties"] == 2 and s["min"] == 0.95
