"""What changed between FCC releases: the history table (smm.history) and the what_changed tool."""
import csv
import shutil

import duckdb
import pytest

from smm import history
from smm.mcp_data import AreaError, DATA_DIR, Model

A, B = "2025-06-30", "2025-12-31"


def score_parquet(path, rows):
    """rows: (fips, name, households, fiber share, tier). The other shares are fixed."""
    values = ", ".join(f"('{f}', '{n}', {h}::DOUBLE, 0.9::DOUBLE, 0.5::DOUBLE, {s}::DOUBLE, 0.2::DOUBLE, '{t}')"
                       for f, n, h, s, t in rows)
    names = ", ".join(("county_fips", "county_name", "households", *history.SHARES, "tier"))
    duckdb.connect().execute(f"COPY (SELECT * FROM (VALUES {values}) t({names})) TO '{path}' (FORMAT parquet)")
    providers_parquet(path.with_name("county_providers.parquet"), [])
    return path


def providers_parquet(path, rows):
    """rows: (fips, provider, coverage)."""
    values = ", ".join(f"('{f}', '{p}', 'terrestrial', {c}::DOUBLE)" for f, p, c in rows) or \
        "('00000', 'nobody', 'terrestrial', 0::DOUBLE)"
    duckdb.connect().execute(f"COPY (SELECT * FROM (VALUES {values}) t(county_fips, provider, kind, coverage)) "
                             f"TO '{path}' (FORMAT parquet)")


@pytest.fixture
def small(tmp_path):
    """Two counties, two releases: the small one gains more points, the big one more households."""
    data = tmp_path / "sources"
    shutil.copytree(DATA_DIR, data)
    out = data / "counties" / "county_history.csv"
    out.unlink(missing_ok=True)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    old = score_parquet(tmp_path / "a" / "county_score.parquet", [("48001", "Anderson County, TX", 1000, 0.10, "Push"),
                                                 ("48201", "Harris County, TX", 100000, 0.50, "Grow")])
    new = score_parquet(tmp_path / "b" / "county_score.parquet", [("48001", "Anderson County, TX", 1000, 0.60, "Grow"),
                                                 ("48201", "Harris County, TX", 100000, 0.45, "Grow")])
    (out.parent / "county_provider_history.csv").unlink(missing_ok=True)
    providers_parquet(old.with_name("county_providers.parquet"),
                      [("48201", "Gone Fiber", 0.4), ("48201", "Stays", 0.8), ("48201", "Tiny", 0.05),
                       ("48001", "Shrinks a little", 0.4)])
    providers_parquet(new.with_name("county_providers.parquet"),
                      [("48201", "Stays", 0.8), ("48001", "Shrinks a little", 0.2)])
    history.write_history({A: old, B: new}, out)
    return data


def test_a_rebuild_replaces_only_its_own_release(small, tmp_path):
    out = small / "counties" / "county_history.csv"
    again = score_parquet(tmp_path / "c.parquet", [("48001", "Anderson County, TX", 1000, 0.70, "Grow")])
    assert history.write_history({B: again}, out) == [A, B]
    with open(out, newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [(r["release"], r["county_fips"]) for r in rows] == [(A, "48001"), (A, "48201"), (B, "48001")]
    assert rows[-1]["share_fiber_100_20"] == "0.7"


def test_what_changed_ranks_by_households_affected(small):
    r = Model.load(small).what_changed(state="TX")
    assert (r["from_release"], r["to_release"], r["counties_compared"]) == (A, B, 2)
    assert [c["county_fips"] for c in r["largest_gains"]] == ["48001"]
    assert r["largest_gains"][0]["households_affected"] == 500
    assert [c["county_fips"] for c in r["largest_losses"]] == ["48201"]
    assert r["counties_up_10_points_or_more"] == 1 and r["counties_down_10_points_or_more"] == 0
    assert r["coverage"]["fiber"]["change_points"] == -4.5
    assert r["tier_changes"] == {"total": 1, "moves": [{"from_tier": "Push", "to_tier": "Grow", "counties": 1}]}


def test_a_large_provider_that_stops_being_reported_is_flagged(small):
    m = Model.load(small)
    r = m.what_changed(state="TX")
    assert r["largest_losses"][0]["providers_dropped"] == ["Gone Fiber"]   # not Tiny, under the 10% floor
    assert r["largest_gains"][0]["providers_dropped"] == []                # halved isn't dropped
    assert r["providers_dropped"] == {"counties": 1, "of_counties_down_10_points_or_more": 0,
                                      "most_counties": [{"provider": "Gone Fiber", "counties": 1}]}
    assert m.what_changed(area="48201")["providers_dropped"] == [
        {"provider": "Gone Fiber", "from_coverage": 0.4, "to_coverage": 0.0}]


def test_what_changed_for_one_county(small):
    r = Model.load(small).what_changed(area="48001")
    assert [x["release"] for x in r["by_release"]] == [A, B]
    assert r["change_points"]["fiber"] == 50.0 and r["change_points"]["cable"] == 0.0


@pytest.mark.parametrize("kwargs, msg", [
    ({"measure": "dsl"}, "Unknown measure"),
    ({"from_release": "2020-06-30"}, "No FCC release"),
    ({"from_release": B, "to_release": A}, "must be earlier"),
    ({"n": 0}, "between 1 and 50"),
])
def test_what_changed_errors(small, kwargs, msg):
    with pytest.raises(AreaError, match=msg):
        Model.load(small).what_changed(**kwargs)


def test_what_changed_without_history(small):
    (small / "counties" / "county_history.csv").unlink()
    with pytest.raises(AreaError, match="only one FCC release"):
        Model.load(small).what_changed()


def test_committed_history_matches_the_site_data():
    """The newest release in the history is the build on the site, so the two can't drift apart."""
    m = Model.load()
    newest = str(m.info["fcc_as_of"])
    assert m.releases[-1] == newest
    differs = " OR ".join(f"abs(h.{c} - s.{c}) > 0.0005" for c in history.SHARES)
    v1 = "tier_v1" if m.has_capacity else "tier"
    n, bad = m.con.execute(
        f"SELECT count(*), count(*) FILTER (WHERE {differs} OR h.tier <> s.{v1}) "
        f"FROM county s LEFT JOIN history h ON h.county_fips = s.county_fips AND h.release = ?", [newest]).fetchone()
    assert n > 3000 and bad == 0
