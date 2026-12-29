"""Weekend 7: the capacity pipeline on a small made-up world (tests/capacity_world.py)."""
import csv
import math

import duckdb
import pytest

import capacity_world as world
from smm import bead, capacity, hold, latitude, locations


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return world.build_world(tmp_path_factory.mktemp("capacity"))


# ---------- latitude ----------

def test_footprint_matches_the_geometry():
    # 550 km up, 25 degrees above the horizon: about 8.45 degrees of arc, ~940 km
    assert latitude.footprint_deg(550, 25) == pytest.approx(8.45, abs=0.01)
    assert latitude.footprint_deg(550, 40) < latitude.footprint_deg(550, 25)


def test_one_shell_is_densest_near_its_inclination_and_empty_beyond_its_reach():
    shells = [(53.0, 1000)]
    d = {lat: latitude.density(lat, shells, 2) for lat in (0, 30, 45, 52, 60)}
    assert d[52] > d[45] > d[30] > d[0]
    assert latitude.density(70, shells, 2) == 0
    assert latitude.density(-45, shells, 2) == pytest.approx(d[45])        # symmetric about the equator
    assert latitude.density(52, [(127.0, 1000)], 2) == pytest.approx(d[52])  # retrograde: 180 - i


def test_every_satellite_is_counted_once_over_the_whole_earth():
    shells = [(53.0, 1000), (97.6, 300)]
    w = 1.0
    total = sum(latitude.density(lat, shells, w) * (math.sin(math.radians(min(lat + w, 90)))
                                                    - math.sin(math.radians(max(lat - w, -90))))
                for lat in range(-89, 91, 2))
    assert total == pytest.approx(1300, rel=1e-9)


def test_factor_is_one_at_the_reference_and_higher_in_washington_than_georgia():
    shells = [(i, n) for _, alt, n, i in world.SHELLS if alt >= 400]
    w = latitude.footprint_deg(550, 25)
    assert latitude.factor(38, 38, shells, w) == pytest.approx(1)
    assert latitude.factor(47.5, 38, shells, w) > 1 > latitude.factor(33, 38, shells, w)


def test_read_shells_ignores_satellites_still_raising_orbit(tmp_path):
    shells, date = latitude.read_shells(world.write_shells(tmp_path / "s.csv"), 400)
    assert date == "2026-12-22"
    assert sum(n for _, n in shells) == 1800 + 4400 + 500 + 350
    assert any(i == pytest.approx(53.1) for i, _ in shells)


def test_missing_shells_file_says_how_to_get_it(tmp_path):
    with pytest.raises(SystemExit, match="make celestrak-latest"):
        latitude.read_shells(tmp_path / "nope.csv", 400)


# ---------- FCC location files ----------

def test_as_of_and_technology_come_from_the_file_name():
    import datetime as dt
    name = "bdc_53_Licensed_Fixed_Wireless_fixed_broadband_J26_10dec2026.csv"
    assert locations.as_of_from_name(name) == dt.date(2026, 6, 30)
    assert locations.as_of_from_name(name.replace("J26", "D25")) == dt.date(2025, 12, 31)
    assert locations.tech_from_name(name) == "Licensed_Fixed_Wireless"


def test_locations_count_each_home_once_and_apply_the_service_rule(tmp_path):
    cfg = world.make_config(tmp_path)
    root = world.write_locations(tmp_path)
    s = locations.build_state("WA", cfg, root=root, out_dir=tmp_path)
    wa = [p for p in world.PLACES if p[1] == "WA"]
    assert s["residential"] == sum(p[5] + p[6] for p in wa)                 # one business-only home per place is out
    assert s["served_100_20"] == sum(p[6] for p in wa)                     # slow and high-latency offers don't count
    assert s["starlink_listed"] == s["residential"]
    assert s["as_of"].isoformat() == world.AS_OF
    # without the low-latency rule, the 100/20 high-latency offers count as service
    cfg["capacity"]["require_low_latency"] = False
    s2 = locations.build_state("WA", cfg, root=root, out_dir=tmp_path / "x")
    assert s2["served_100_20"] > s["served_100_20"]


def test_locations_refuse_a_different_release_than_the_county_summaries(tmp_path):
    cfg = world.make_config(tmp_path)
    root = world.write_locations(tmp_path)
    cfg["fcc"]["as_of"] = "2020-12-31"      # any release but the files' own
    with pytest.raises(SystemExit, match=f"as of {world.AS_OF}"):
        locations.build_state("WA", cfg, root=root, out_dir=tmp_path)


def test_locations_read_zip_files_too(tmp_path):
    import zipfile
    cfg = world.make_config(tmp_path)
    root = world.write_locations(tmp_path)
    folder = root / "GA"
    for f in folder.glob("*.csv"):
        with zipfile.ZipFile(f.with_suffix(".zip"), "w") as z:
            z.write(f, f.name)
        f.unlink()
    s = locations.build_state("GA", cfg, root=root, out_dir=tmp_path)
    assert s["residential"] == sum(p[5] + p[6] for p in world.PLACES if p[1] == "GA")


def test_locations_read_a_quoted_name_that_first_appears_late_in_a_file(tmp_path):
    """FCC files quote only names holding a comma, often far past the rows DuckDB samples."""
    cfg = world.make_config(tmp_path)
    folder = tmp_path / "late" / "WA"
    folder.mkdir(parents=True)
    head = ",".join(locations.REQUIRED)
    row = "1,{name},{loc},10,100,20,1,R,WA,530000000000000,88283082a1fffff\n"
    with open(folder / f"bdc_53_Copper_fixed_broadband_{world.AS_OF_CODE}_10dec2026.csv", "w") as fh:
        fh.write(head + "\n")
        fh.writelines(row.format(name="Plain", loc=i) for i in range(30_000))
        fh.write(row.format(name='"Fusion Cloud Services, Inc."', loc=30_000))
    s = locations.build_state("WA", cfg, root=tmp_path / "late", out_dir=tmp_path)
    assert s["residential"] == 30_001


def test_a_california_folder_builds_like_any_other_state(tmp_path):
    """Adding a state is config only: the loader keeps that state's rows and reads its folder."""
    cfg = world.make_config(tmp_path)
    folder = tmp_path / "ca" / "CA"
    folder.mkdir(parents=True)
    head = ",".join(locations.REQUIRED)
    rows = ["1,Starlink,{loc},61,100,20,1,R,CA,060370000000000,8829a1d74bfffff",     # Los Angeles County
            "2,Cable Co,{loc},40,1000,35,1,R,CA,060370000000000,8829a1d74bfffff"]
    with open(folder / "bdc_06_Mixed_fixed_broadband_J26_10dec2026.csv", "w") as fh:
        fh.write(head + "\n")
        for i in range(10):
            fh.write(rows[0].format(loc=i) + "\n")
            if i < 4:
                fh.write(rows[1].format(loc=i) + "\n")
        fh.write("1,Starlink,99,61,100,20,1,R,NV,320030000000000,8829a1d74bfffff\n")   # another state's row
    s = locations.build_state("CA", cfg, root=tmp_path / "ca", out_dir=tmp_path)
    assert (s["locations"], s["residential"], s["served_100_20"], s["starlink_listed"]) == (10, 10, 4, 10)
    assert (tmp_path / "locations_ca.parquet").exists()


def test_committed_build_covers_every_capacity_state():
    """config's capacity.states and the committed site data must agree: change one, rebuild the other."""
    import csv as _csv
    from smm.paths import ROOT, config
    info = next(_csv.DictReader(open(ROOT / "site" / "sources" / "meta" / "build_info.csv")))
    want = [s.upper() for s in config()["capacity"]["states"]]
    assert info["capacity_states"].split() == want, (
        f"capacity.states is {want} but the committed build covers {info['capacity_states']!r}. Run the capacity "
        "steps for the new state (README, Capacity model) and commit site/sources/.")


def test_missing_location_folder_says_where_to_download(tmp_path):
    with pytest.raises(SystemExit, match="data/raw/fcc/README.md"):
        locations.state_files("WA", tmp_path)


# ---------- BEAD ----------

def test_bead_joins_awardees_and_keeps_only_the_capacity_states(tmp_path):
    cfg = world.make_config(tmp_path)
    world.write_bead(tmp_path / "bead")
    s = bead.build(cfg, raw=tmp_path / "bead", out=tmp_path / "b.parquet")
    assert set(s["states"]) == {"WA", "GA"}                                  # the Texas row with a clashing id is out
    wa = s["states"]["WA"]
    assert wa == {"locations": 20 + 100 + 300 + 50 + 40 + 10 + 5, "terrestrial": 160, "fiber": 160, "spacex": 355,
                  "amazon_leo": 10, "no_technology": 0, "no_awardee": 0}
    assert s["states"]["GA"]["spacex"] == 200


def test_bead_names_the_missing_column(tmp_path):
    cfg = world.make_config(tmp_path)
    raw = world.write_bead(tmp_path / "bead")
    rows = list(csv.DictReader(open(raw / "LOCATION.csv")))
    with open(raw / "LOCATION.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["State", "BSL", "Project ID", "Technology Code"])
        w.writeheader()
        w.writerows({"State": r["State"], "BSL": r["Location ID"], "Project ID": r["Project ID"],
                     "Technology Code": r["Technology Code"]} for r in rows)
    with pytest.raises(SystemExit, match="bead.columns.location_id"):
        bead.build(cfg, raw=raw, out=tmp_path / "b.parquet")


def test_bead_profile_runs(tmp_path, capsys):
    cfg = world.make_config(tmp_path)
    bead.profile(cfg, raw=world.write_bead(tmp_path / "bead"))
    out = capsys.readouterr().out
    assert "every column was found" in out and "Space Exploration" in out


# ---------- hexes and Hold ----------

def test_hexes_split_by_county_and_match_award_locations(built):
    st = built["stats"]
    assert st["hexes"] == len(world.PLACES) and st["bad_res8"] == 0
    wa = st["bead"]["WA"]
    assert (wa["awards"], wa["matched"], wa["spacex"], wa["spacex_matched"]) == (525, 520, 355, 350)
    assert (wa["terrestrial_matched"], wa["terrestrial_at_served"]) == (160, 15)     # Seattle's 15 at served homes
    n = built["con"].execute("SELECT count(*), sum(residential), sum(unserved) FROM hex_parts").fetchone()
    assert n == (len(world.PLACES), sum(p[5] + p[6] for p in world.PLACES), sum(p[5] for p in world.PLACES))


def test_hold_needs_a_push_or_grow_county_over_the_ceiling(built):
    c = built["counties"]
    assert c["53041"]["tier"] == "Hold" and c["53041"]["tier_v1"] == "Push" and c["53041"]["hold_share"] == 1
    assert c["13291"]["tier"] == "Hold"
    assert c["53047"]["hold_share"] == 1 and c["53047"]["tier"] == "Low priority"   # over, but Low stays Low
    assert c["53033"]["tier"] == "Grow" and c["53033"]["hold_share"] == 0
    assert c["13051"]["tier"] == "Grow"


def test_window_closing_and_bead_counts(built):
    c = built["counties"]
    assert c["53019"]["window_closing"] and c["53019"]["bead_terrestrial_share"] == pytest.approx(0.4)
    assert c["53019"]["bead_amazon_leo"] == 10
    assert not c["53041"]["window_closing"]                                 # 100 of 800 is under 25%
    assert (c["53041"]["bead_fiber"], c["53041"]["bead_spacex"]) == (100, 300)


def test_bead_share_counts_only_awards_at_unserved_homes(built):
    """Seattle: 20 fiber awards, 15 at homes the FCC map lists with cable 100/20 and 5 at its 5 unserved homes.
    Counting all 20 against 5 unserved homes would say 400%."""
    king = built["counties"]["53033"]
    assert (king["bead_terrestrial"], king["bead_terrestrial_unserved"], king["unserved_locations"]) == (20, 5, 5)
    assert king["bead_terrestrial_share"] == 1 and king["window_closing"]
    for fips, c in built["counties"].items():
        assert c["bead_terrestrial_unserved"] <= min(c["bead_terrestrial"], c["unserved_locations"]), fips
        assert c["bead_terrestrial_share"] is None or 0 <= c["bead_terrestrial_share"] <= 1, fips
    n = built["con"].execute("SELECT count(*) FROM hex_parts WHERE bead_terrestrial_unserved > unserved "
                             "OR bead_terrestrial_unserved > bead_terrestrial").fetchone()[0]
    assert n == 0


def test_a_higher_ceiling_lifts_hold_and_a_higher_take_rate_brings_it_back(built):
    con, cfg = built["con"], built["cfg"]
    p = hold.Params.from_config(cfg["capacity"])
    shares = hold.counties(con, "hex_parts", p.with_(ceiling_subscribers_per_cell=500))
    assert shares["53041"]["hold_share"] == 0
    shares = hold.counties(con, "hex_parts", p.with_(ceiling_subscribers_per_cell=500, take_rate_unserved=1.0))
    assert shares["53041"]["hold_share"] == 1
    assert hold.tier("Push", 0.49, p) == "Push" and hold.tier("Push", 0.5, p) == "Hold"
    assert hold.tier("Low priority", 1.0, p) == "Low priority" and hold.tier("Grow", None, p) == "Grow"


@pytest.mark.parametrize("bad", [{"ceiling_subscribers_per_cell": 0}, {"take_rate_unserved": 1.5},
                                 {"hold_min_share": -0.1}])
def test_params_reject_impossible_values(bad):
    p = hold.Params.from_config(world.config()["capacity"]).with_(**bad)
    with pytest.raises(ValueError):
        p.check()


def test_ceiling_scales_with_hex_area():
    assert capacity.area_scale(5) == pytest.approx(1)
    assert capacity.area_scale(6) == pytest.approx(1 / 7, rel=0.01)


def test_capacity_check_reports(built, tmp_path, capsys):
    from smm import capacity_check
    con = built["con"]
    con.execute("CREATE OR REPLACE TABLE score AS SELECT county_fips, tier, county_fips || ' County' AS county_name, "
                "0.5 AS share_terrestrial_100_20 FROM read_parquet(?)", [str(world.write_score(tmp_path / "s.parquet"))])
    p = hold.Params.from_config(built["cfg"]["capacity"])
    b = capacity_check.bead_in_hold(con, p)
    assert b["WA"]["spacex_awards"] == 350 and b["WA"]["spacex_in_hold"] == 350   # Lewis and Okanogan are over
    assert b["GA"]["spacex_share"] == 1
    assert capacity_check.hold_counties(con, p) == {"WA": 1, "GA": 1}
    over = capacity_check.furthest_over(con, p)
    assert {r[0] for r in over} == {"WA", "GA"} and all(r[5] > 1 for r in over)
    bands = capacity_check.by_latitude(con, p)
    assert sum(r[2] for r in bands) == sum(pl[5] for pl in world.PLACES)
