"""The BEAD share under the model's and BEAD's definitions of service (smm.bead_ulfw)."""
import capacity_world as world
import duckdb
import pytest

from smm import bead_ulfw, locations


def make(rows, awards):
    con = duckdb.connect()
    con.execute("CREATE TABLE loc (state VARCHAR, location_id VARCHAR, h3_res8 VARCHAR, county_fips VARCHAR, "
                "residential BOOLEAN, served_100_20 BOOLEAN, served_100_20_reliable BOOLEAN)")
    con.executemany("INSERT INTO loc VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute("CREATE TABLE bead (state VARCHAR, location_id VARCHAR, terrestrial BOOLEAN)")
    con.executemany("INSERT INTO bead VALUES (?, ?, ?)", awards)
    return con


def test_unlicensed_only_homes_join_both_sides_of_the_bead_share():
    # county A: 4 unserved, 4 served only by unlicensed fixed wireless, 2 with cable
    rows = [("WA", f"u{i}", "h", "53001", True, False, False) for i in range(4)]
    rows += [("WA", f"w{i}", "h", "53001", True, True, False) for i in range(4)]
    rows += [("WA", f"c{i}", "h", "53001", True, True, True) for i in range(2)]
    rows += [("WA", "biz", "h", "53001", False, False, False)]           # not residential: ignored
    awards = [("WA", "u0", True), ("WA", "w0", True), ("WA", "w1", True), ("WA", "w2", True),
              ("WA", "c0", True), ("WA", "u1", False)]                    # u1 is a satellite award
    (r,) = bead_ulfw.county_compare(make(rows, awards), 0.25)
    assert (r["awards_model"], r["unserved_model"]) == (1, 4)
    assert r["share_model"] == pytest.approx(0.25) and r["window_model"]
    assert (r["awards_bead"], r["unserved_bead"]) == (4, 8)
    assert r["share_bead"] == pytest.approx(0.5) and r["window_bead"]
    assert (r["ulfw_only"], r["awards_ulfw_only"]) == (4, 3)


def test_the_share_can_fall_and_turn_window_closing_off():
    rows = [("WA", f"u{i}", "h", "53063", True, False, False) for i in range(4)]
    rows += [("WA", f"w{i}", "h", "53063", True, True, False) for i in range(8)]
    awards = [("WA", "u0", True)]
    (r,) = bead_ulfw.county_compare(make(rows, awards), 0.25)
    assert r["window_model"] and not r["window_bead"]
    text = bead_ulfw.report([r], {"53063": "Spokane County, Washington"}, 0.25)
    assert "turns off in 1" in text and "Spokane: model 1 / 4 = 25%; BEAD 1 / 12 = 8%" in text


def test_locations_mark_only_bead_reliable_technologies(tmp_path):
    cfg = world.make_config(tmp_path)
    root = world.write_locations(tmp_path)
    # a fast unlicensed fixed wireless offer at one home in the made-up world's WA files
    folder = root / "WA"
    f = next(folder.glob("*Unlicensed_Fixed_Wireless*"))
    text = f.read_text().splitlines()
    head, first = text[0], text[1].split(",")
    cols = head.split(",")
    first[cols.index("max_advertised_download_speed")] = "200"
    first[cols.index("max_advertised_upload_speed")] = "50"
    f.write_text("\n".join([head, ",".join(first)] + text[2:]) + "\n")
    s = locations.build_state("WA", cfg, root=root, out_dir=tmp_path)
    ((served, reliable),) = duckdb.sql(
        f"SELECT count(*) FILTER (WHERE served_100_20), count(*) FILTER (WHERE served_100_20_reliable) "
        f"FROM read_parquet('{s['out']}') WHERE residential").fetchall()
    assert served == reliable + 1


def test_a_state_without_the_new_column_is_skipped_not_fatal(tmp_path):
    con = duckdb.connect()
    new = tmp_path / "locations_wa.parquet"
    old = tmp_path / "locations_ca.parquet"
    con.execute(f"COPY (SELECT 'a' AS location_id, 'h' AS h3_res8, '53063' AS county_fips, true AS residential, "
                f"false AS served_100_20, false AS served_100_20_reliable) TO '{new}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT 'b' AS location_id, 'h' AS h3_res8, '06001' AS county_fips, true AS residential, "
                f"false AS served_100_20) TO '{old}' (FORMAT parquet)")
    bead_file = tmp_path / "bead.parquet"
    con.execute(f"COPY (SELECT 'WA' AS state, 'a' AS location_id, true AS terrestrial) TO '{bead_file}' (FORMAT parquet)")
    skipped = bead_ulfw.load(con, {"WA": new, "CA": old}, bead_file)
    assert len(skipped) == 1 and skipped[0].startswith("CA:")
    (r,) = bead_ulfw.county_compare(con, 0.25)
    assert r["state"] == "WA" and r["window_model"]
