"""Weekend 5: competitor_view and the competition input in the MCP tools, on made-up site data.

The real committed build is checked by test_mcp.py and the eval. These tests use the made-up counties
from smm.site_sample, so they also cover a build that has the competitor layer before the real one does.
"""
import datetime as dt
import math

import pytest

from smm import site_sample
from smm.export_site import PROVIDER_FIELDS, build_info, write_csv
from smm.mcp_data import COMPETITOR_COLUMNS, AreaError, Model
from smm.mcp_server import build_server, instructions
from smm.paths import config


@pytest.fixture(scope="module")
def sample_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("sources")
    rows = site_sample.sample_rows()
    write_csv(d / "counties" / "county_score.csv", [{k: r.get(k) for k in site_sample.FIELDS} for r in rows])
    write_csv(d / "counties" / "county_providers.csv", site_sample.sample_providers(rows), PROVIDER_FIELDS)
    write_csv(d / "meta" / "build_info.csv", build_info(rows, config(), dt.date(2026, 12, 20)))
    return d


@pytest.fixture(scope="module")
def sm(sample_dir):
    return Model.load(sample_dir)


def first(sm, where):
    return sm.con.execute(f"SELECT county_fips FROM county WHERE {where} ORDER BY county_fips LIMIT 1").fetchone()[0]


def test_layer_is_detected(sm):
    assert sm.has_competition and sm.has_providers
    assert [i[0] for i in sm.inputs] == ["need", "ability_to_pay", "headroom", "competition"]
    assert sum(sm.weights().values()) == pytest.approx(1.0)
    assert sm.weights()["competition"] == pytest.approx(0.15 / 1.15)


def test_old_build_without_the_layer(tmp_path, sample_dir):
    """A build from before weekend 5: three inputs, and competitor_view explains what's missing."""
    import csv
    rows = list(csv.DictReader(open(sample_dir / "counties" / "county_score.csv")))
    old_cols = [c for c in rows[0] if c not in COMPETITOR_COLUMNS]
    write_csv(tmp_path / "counties" / "county_score.csv", [{k: r[k] for k in old_cols} for r in rows])
    info = list(csv.DictReader(open(sample_dir / "meta" / "build_info.csv")))[0]
    write_csv(tmp_path / "meta" / "build_info.csv", [{k: v for k, v in info.items() if k != "w_competition"}])
    old = Model.load(tmp_path)
    assert not old.has_competition and len(old.inputs) == 3
    with pytest.raises(AreaError, match="no competitor layer"):
        old.competitor_view("53003")
    with pytest.raises(AreaError, match="no competitor layer"):
        old.top_markets(conversion_target=True)
    assert "not in this build's score" in instructions(old)
    assert "competition" not in old.data_freshness()["weights"]


def test_explain_has_four_inputs_that_rebuild_fit(sm):
    for fips in sm.con.execute("SELECT county_fips FROM county WHERE score_rank <= 5").fetchall():
        e = sm.explain_area(fips[0])
        assert [i["input"] for i in e["inputs"]] == ["Need", "Ability to pay", "Headroom", "Competition"]
        assert "four inputs" in e["how_the_score_is_made"]
        rebuilt = 0.5 * math.prod(i["effect_on_fit"] for i in e["inputs"])
        assert rebuilt == pytest.approx(e["fit"], abs=0.01)
        comp = e["inputs"][3]["raw"]
        assert set(comp) >= {"competitive_pressure", "share_fixed_wireless_100_20", "terrestrial_providers"}
        assert "conversion_target" in e


def test_competitor_view(sm):
    fips = first(sm, "score_rank IS NOT NULL")
    v = sm.competitor_view(fips)
    c = sm.county(fips)
    assert v["technologies_at_100_20"]["fiber"] == c["share_fiber_100_20"]
    assert v["competitive_pressure"]["value"] == c["competitive_pressure"]
    assert v["competitive_pressure"]["input"] == "Competition" and "effect_on_fit" in v["competitive_pressure"]
    terr = v["providers"]["terrestrial"]
    assert terr and [t["share_of_homes"] for t in terr] == sorted((t["share_of_homes"] for t in terr), reverse=True)
    assert {s["kind"] for s in v["providers"]["satellite"]} == {"Starlink", "high-orbit satellite"}
    assert all(n == "Sample Wireless Carrier" for n in v["providers"]["wireless_carriers"])
    assert "any technology" in v["providers"]["count_note"]


def test_conversion_reasons(sm):
    yes = sm.competitor_view(first(sm, "conversion_target"))["conversion_target"]
    assert yes["flag"] is True and "before Starlink" in yes["why"] and "not in the score" in yes["rule"]
    no = sm.competitor_view(first(sm, "conversion_target = false"))["conversion_target"]
    assert no["flag"] is False and no["why"].startswith("Not a conversion target:")
    unknown = sm.competitor_view(first(sm, "conversion_target IS NULL"))
    assert unknown["conversion_target"]["flag"] is None and "Unknown" in unknown["conversion_target"]["why"]
    assert unknown["national_rank"] is None and "input" not in unknown["competitive_pressure"]


def test_top_markets_conversion_filter(sm):
    r = sm.top_markets(conversion_target=True, n=50)
    assert r["counties"] and all(c["conversion_target"] is True for c in r["counties"])
    assert r["filters"]["conversion_target"] is True
    n_true = sm.con.execute("SELECT count(*) FROM county WHERE conversion_target AND score_rank IS NOT NULL").fetchone()[0]
    assert r["total_matching"] == n_true
    r = sm.top_markets(conversion_target=False, n=50)
    assert all(c["conversion_target"] is False for c in r["counties"])


def test_compare_and_freshness_and_dictionary(sm):
    a, b = (r[0] for r in sm.con.execute("SELECT county_fips FROM county WHERE score_rank <= 2 ORDER BY 1").fetchall())
    r = sm.compare_areas([a, b])
    assert "p_competition" in r["counties"][0] and "Competition" in r["strongest_by_input"]
    f = sm.data_freshness()
    assert f["sources"][-1]["as_of"] == "2015-2019 5-year" and f["weights"]["competition"] == 0.15
    assert "conversion_targets" in f
    assert "`competitive_pressure`" in sm.data_dictionary() and "county_providers.csv" in sm.data_dictionary()


def test_server_tool_over_the_sample(sm):
    import anyio
    server = build_server(sm)
    assert "competitor_view" in instructions(sm)

    async def go():
        tools = {t.name: t for t in await server.list_tools()}
        res = await server.call_tool("competitor_view", {"area": first(sm, "score_rank IS NOT NULL")})
        return tools, res

    tools, res = anyio.run(go)
    assert tools["competitor_view"].annotations.read_only_hint
    assert "conversion_target" in tools["top_markets"].input_schema["properties"]
    assert res is not None
