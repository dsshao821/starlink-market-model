"""Runs on small made-up fixtures, so it needs no downloads or API key."""
from pathlib import Path

import duckdb

import shutil

import pytest

from smm.build_county_base import build, check_unique
from smm.check_starlink_coverage import coverage_stats
from smm.ingest_acs import ct_towns_to_old_counties, read_ct_crosswalk, replace_ct_regions, to_parquet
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
    rel = build(con, acs, CFG)
    check_unique(con, rel)  # the Urban and Rural fixture rows must not fan out the join
    fetched = rel.fetchall()
    assert len(fetched) == 2
    rows = {r[0]: r for r in fetched}
    la, yk = rows["06037"], rows["02290"]
    assert yk[3] is None  # Census "-666666666" becomes null income
    assert round(yk[4], 2) == 0.20  # satellite share
    assert round(la[7], 2) == 0.97 and round(yk[7], 2) == 0.12  # terrestrial 100/20
    # unserved FCC units by area type, from the Urban and Rural fixture rows (3.4M at 50%; 2,500 at 80%)
    assert la[8] == 1_700_000 and la[9] is None
    assert yk[8] is None and round(yk[9]) == 500


def test_starlink_detection_and_coverage():
    con = duckdb.connect()
    register(con, FIX)
    ids = starlink_provider_ids(con)
    assert ids == ["430076"]
    s = coverage_stats(con, ids, "County")
    # Kalawao has no Starlink row, so it counts as 0 instead of dropping out
    assert s["counties"] == 3 and s["no_starlink_row"] == 1
    assert s["min"] == 0.0 and s["max"] == 0.99  # Yukon's Mobile Broadband row (1.0) is ignored


def test_duplicate_guards(tmp_path):
    for f in FIX.glob("*.csv"):
        shutil.copy(f, tmp_path / f.name)
    with open(tmp_path / "provider_summary.csv", "a") as fh:
        fh.write("County,06037,Los Angeles County,Fixed Broadband,430076,0.50,0.50\n")
    con = duckdb.connect()
    register(con, tmp_path)
    with pytest.raises(ValueError, match="more than one Starlink row"):
        coverage_stats(con, ["430076"], "County")

    dup = con.sql("SELECT * FROM (VALUES ('06037'), ('06037'), ('02290')) t(county_fips)")
    with pytest.raises(ValueError, match="duplicate counties"):
        check_unique(con, dup)


def test_diagnose_unmatched_and_lowest(tmp_path):
    from smm.diagnose import connecticut_hint, lowest_coverage, unmatched

    for f in FIX.glob("*.csv"):
        shutil.copy(f, tmp_path / f.name)
    with open(tmp_path / "geo_summary.csv", "a") as fh:
        fh.write("Total,County,09001,Fairfield County,R,Any Terrestrial,370000,1.0,0.95\n")
    rows = ACS_ROWS + [
        ["Western Connecticut Planning Region, Connecticut", "100000", "350000", "330000", "4000", "1000", "15000", "09", "190"],
    ]
    acs = tmp_path / "acs.parquet"
    to_parquet(rows, acs)
    con = duckdb.connect()
    register(con, tmp_path)
    u = unmatched(con, acs, CFG["fcc"])
    assert [r[0] for r in u["acs_only"]] == ["09190"]
    assert [r[0] for r in u["fcc_only"]] == ["09001", "15005"]
    assert connecticut_hint(u).startswith("Connecticut: ACS uses the 9 planning regions")

    low = lowest_coverage(con, ["430076"], CFG["fcc"], n=2)
    assert low[0][0] in {"09001", "15005"} and low[0][4] is True  # no Starlink row, counted as 0


def test_connecticut_rollup_to_old_counties():
    xw = read_ct_crosswalk()
    assert set(v for v in xw.values()) == {f"09{c}" for c in ("001", "003", "005", "007", "009", "011", "013", "015")}
    header = ["NAME"] + ["B19013_001E", "B28002_001E", "B28002_002E", "B28002_009E", "B28002_010E", "B28002_013E"] + ["state", "county", "county subdivision"]
    # Bridgeport and Easton are both Fairfield County towns in the Greater Bridgeport Planning Region (120)
    towns = [header,
        ["Bridgeport town", "60000", "1000", "800", "10", "5", "100", "09", "120", "08070"],
        ["Easton town", "140000", "3000", "2900", "20", "10", "30", "09", "120", "23890"]]
    old = ct_towns_to_old_counties(towns, xw)
    assert old[1][-2:] == ["09", "001"] and old[1][0] == "Fairfield County, Connecticut"
    assert old[1][2] == "4000"                       # households are summed
    assert old[1][1] == str(round((60000 * 1000 + 140000 * 3000) / 4000))  # income is household-weighted
    county_header = header[:-1]
    rows = [county_header,
            ["Greater Bridgeport Planning Region, Connecticut", "1", "4000", "3700", "30", "15", "130", "09", "120"],
            ["Los Angeles County, California", "87760", "3400000", "3100000", "60000", "20000", "200000", "06", "037"]]
    out = replace_ct_regions(rows, old)
    fips = [r[-2] + r[-1] for r in out[1:]]
    assert fips == ["06037", "09001"]                # the planning region row is gone
