"""Weekend 7: what_if, export_territory_list, Hold and hexes in the MCP server.

Two builds, both from the committed county table with any real capacity model taken off: one as is (as before
the first real weekend 7 run) and one with the made-up capacity world from tests/capacity_world.py laid over it."""
import csv
import io

import anyio
import pytest

import capacity_world as world
from smm.mcp_data import AreaError, Model
from smm.mcp_server import build_server, instructions


@pytest.fixture(scope="module")
def old(tmp_path_factory):
    return Model.load(world.pre_capacity_dir(tmp_path_factory.mktemp("old_site")))


@pytest.fixture(scope="module")
def m(tmp_path_factory):
    return Model.load(world.site_data_dir(tmp_path_factory.mktemp("cap_site")))


# ---------- a build with no capacity model ----------

def test_what_if_with_nothing_changed_changes_nothing(old):
    r = old.what_if()
    assert r["changed_tier"]["count"] == 0
    assert r["tier_counts"]["build"] == r["tier_counts"]["scenario"]
    assert "Nothing was changed" in " ".join(r["notes"])
    # recomputed from rounded percentiles, the build lands within a county or two of the published tiers
    published = old.data_freshness()["tiers"]
    for t in ("Push", "Grow", "Low priority"):
        assert abs(r["tier_counts"]["build"][t] - published[t]) <= 2


def test_what_if_reproduces_the_published_ranks(old):
    r = old.what_if(n=25)
    top = old.top_markets(n=25)["counties"]
    assert [c["county_fips"] for c in r["top_counties"]] == [c["county_fips"] for c in top]
    assert all(c["rank_scenario"] == c["rank_build"] for c in r["top_counties"])


def test_what_if_weights_move_counties(old):
    r = old.what_if({"need": 0.9}, n=5)
    assert r["changes"]["weights"] == {"need": {"build": 0.45, "scenario": 0.9}}
    assert r["changed_tier"]["count"] > 0 and len(r["changed_tier"]["counties"]) == 5
    assert sum(r["tier_counts"]["scenario"].values()) == sum(r["tier_counts"]["build"].values())
    assert r["scenario"]["weights_as_shares"]["need"] == pytest.approx(0.9 / 1.6, abs=0.001)
    # aliases and a zero weight are fine
    assert old.what_if({"Ability": 0})["scenario"]["weights"]["ability_to_pay"] == 0


def test_what_if_scope_counts_one_state(old):
    r = old.what_if(state="Washington")
    assert r["scope"] == "WA"
    assert sum(r["tier_counts"]["build"].values()) == old.top_markets(state="WA", n=50)["total_matching"]
    assert all(c["state"] == "WA" for c in r["top_counties"])


@pytest.mark.parametrize("kwargs, msg", [
    ({"weights": {"speed": 1}}, "Unknown weight 'speed'"),
    ({"weights": {"need": -1}}, "zero or more"),
    ({"weights": {"need": "lots"}}, "must be a number"),
    ({"weights": {"need": 0, "ability_to_pay": 0, "headroom": 0, "competition": 0}}, "more than zero"),
    ({"ceiling_subscribers_per_cell": 200}, "no capacity model yet"),
    ({"n": 0}, "between 1 and 50"),
])
def test_what_if_errors_are_plain(old, kwargs, msg):
    with pytest.raises(AreaError, match=msg):
        old.what_if(**kwargs)


def test_territory_list_is_a_crm_shaped_csv(old):
    r = old.export_territory_list(state="WA", tier="Push")
    rows = list(csv.DictReader(io.StringIO(r["csv"])))
    assert r["rows"] == len(rows) == old.top_markets(state="WA", tier="Push", n=50)["total_matching"]
    assert list(rows[0]) == r["columns"]
    assert {row["priority"] for row in rows} == {"Push"}
    assert int(rows[0]["national_rank"]) < int(rows[-1]["national_rank"])
    assert r["filename"] == "territories_wa_push_county.csv"


def test_territory_list_by_region(old):
    r = old.export_territory_list(region="pacific", tier="Grow")
    states = {row["state"] for row in csv.DictReader(io.StringIO(r["csv"]))}
    assert states <= {"AK", "CA", "HI", "OR", "WA"} and r["filters"]["scope"] == "Pacific"


@pytest.mark.parametrize("kwargs, msg", [
    ({}, "Give a state"),
    ({"state": "WA", "region": "West"}, "not both"),
    ({"region": "Atlantis"}, "Unknown region"),
    ({"region": "South"}, "more than 500"),
    ({"state": "WA", "level": "hex"}, "no capacity model yet"),
    ({"state": "WA", "tier": "Hold"}, "No county is Hold yet"),
    ({"state": "WA", "level": "tract"}, "county or hex"),
])
def test_territory_list_errors(old, kwargs, msg):
    with pytest.raises(AreaError, match=msg):
        old.export_territory_list(**kwargs)


def test_hex_ids_need_the_capacity_model(old):
    with pytest.raises(AreaError, match="looks like an H3 hex id"):
        old.explain_area("8528d2dbfffffff")
    assert "There is no Hold tier in this build" in instructions(old)


# ---------- with the capacity model ----------

def test_hold_is_a_tier_now(m):
    assert m.has_capacity and m.capacity_states == ["WA", "GA"]
    r = m.top_markets(tier="Hold")
    assert {c["county_fips"] for c in r["counties"]} == {"53041", "13291"}
    assert m.data_freshness()["tiers"]["Hold"] == 2
    assert "Hold (only in WA and GA)" in instructions(m)
    none = m.top_markets(state="TX", tier="hold")
    assert none["total_matching"] == 0 and "only modelled in WA, GA" in none["note"]


def test_explain_area_says_why_a_county_is_hold(m):
    e = m.explain_area("Lewis County, WA")
    assert e["tier"] == "Hold" and e["tier_rule"]["rule"] == "hold"
    assert e["tier_rule"]["county"] == {"tier_v1": "Push", "hold_share": 1.0}
    assert e["why_this_tier"].startswith("Hold: on the v1 rules it is Push")
    cap = e["capacity"]
    assert cap["modelled"] and cap["hold_hexes"] == 1 and cap["hexes_over_ceiling"][0]["unserved_homes"] == 800
    assert cap["bead"]["starlink_awards"] == 300 and cap["window_closing"]["flag"] is False
    assert "not facts" in cap["assumptions"]["note"]
    assert m.explain_area("Kern County, CA")["capacity"]["modelled"] is False
    ok = m.explain_area("Okanogan County, WA")
    assert ok["tier"] == "Low priority" and ok["capacity"]["hold_share"] == 1      # over, but Low stays Low


def test_explain_area_takes_a_hex(m):
    lewis = m.explain_area("Lewis County, WA")["capacity"]["hexes_over_ceiling"][0]["h3"]
    h = m.explain_area(lewis.upper())
    assert h["priority"] == "Hold" and h["over_ceiling"] and h["homes"]["unserved"] == 800
    assert h["demand"] > h["ceiling"] and h["counties"][0]["county_fips"] == "53041"
    with pytest.raises(AreaError, match="No hex"):
        m.explain_area("852a1073fffffff")


def test_what_if_capacity_assumptions(m):
    assert m.what_if()["changed_tier"]["count"] == 0
    up = m.what_if(ceiling_subscribers_per_cell=500)
    moved = {c["county_fips"]: (c["from"], c["to"]) for c in up["changed_tier"]["counties"]}
    assert moved == {"53041": ("Hold", "Push"), "13291": ("Hold", "Push")}
    assert up["tier_counts"]["scenario"]["Hold"] == 0
    assert up["changes"]["capacity"] == {"ceiling_subscribers_per_cell": {"build": 114.0, "scenario": 500.0}}
    back = m.what_if(ceiling_subscribers_per_cell=500, take_rate_unserved=1.0)
    assert back["tier_counts"]["scenario"]["Hold"] == 2
    assert m.what_if(hold_min_share=1.0)["tier_counts"]["scenario"]["Hold"] == 2
    with pytest.raises(AreaError, match="between 0 and 1"):
        m.what_if(take_rate_served=2)


def test_hex_territories(m):
    r = m.export_territory_list(state="WA", level="hex")
    rows = list(csv.DictReader(io.StringIO(r["csv"])))
    assert len(rows) == 4 and rows[0]["priority"] == "Hold"
    assert [int(x["addressable_households"]) for x in rows] == sorted((int(x["addressable_households"]) for x in rows),
                                                                     reverse=True)
    ferry = next(x for x in rows if "Ferry" in x["territory_name"])
    assert ferry["flags"] == "window closing"
    assert len(list(csv.DictReader(io.StringIO(m.export_territory_list(state="GA", level="hex", tier="Hold")["csv"])))) == 1
    with pytest.raises(AreaError, match="only in WA, GA"):
        m.export_territory_list(state="TX", level="hex")
    counties = m.export_territory_list(state="WA", tier="Hold")
    assert counties["rows"] == 1


def test_capacity_sources_and_dictionary(m):
    f = m.data_freshness()
    names = " ".join(s["source"] for s in f["sources"])
    assert "location files" in names and "CelesTrak" in names and "BEAD" in names
    assert f["capacity_assumptions"]["ceiling_subscribers_per_cell"] == 114
    assert "hold_share" in m.data_dictionary() and "hex_capacity.csv" in m.data_dictionary()


def test_new_tools_work_over_stdio_schema(m):
    server = build_server(m)

    async def go():
        return await server.call_tool("what_if", {"weights": {"need": 0.9}, "n": 3})

    out = anyio.run(go)
    assert out is not None


def test_bead_share_counts_only_unserved_homes(m):
    """King County's made-up hex: 20 fiber awards, 15 of them at homes the FCC map lists as served."""
    bead = m.explain_area("King County, WA")["capacity"]["bead"]
    assert (bead["terrestrial_awards"], bead["terrestrial_awards_at_unserved_homes"]) == (20, 5)
    assert bead["terrestrial_share_of_unserved"] == 1.0
    rows = list(csv.DictReader(io.StringIO(m.export_territory_list(state="WA", level="hex")["csv"])))
    assert next(x for x in rows if "King" in x["territory_name"])["flags"] == "window closing"


def test_a_build_without_the_unserved_award_count_still_caps_the_share(tmp_path):
    """An older build has bead_terrestrial only: the hex flag then caps each row at its unserved homes."""
    src = world.site_data_dir(tmp_path)
    for name in ("county_score.csv", "hex_capacity.csv"):
        path = src / "counties" / name
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        keep = [c for c in rows[0] if c != "bead_terrestrial_unserved"]
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=keep, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    old = Model.load(src)
    assert old.has_capacity and not old.has_bead_unserved
    assert "terrestrial_awards_at_unserved_homes" not in old.explain_area("King County, WA")["capacity"]["bead"]
    rows = list(csv.DictReader(io.StringIO(old.export_territory_list(state="WA", level="hex")["csv"])))
    assert next(x for x in rows if "King" in x["territory_name"])["flags"] == "window closing"
