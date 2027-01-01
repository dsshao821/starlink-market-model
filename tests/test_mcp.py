"""Weekend 4: the MCP server's queries, on the committed site data (the real build)."""
import csv
import math

import anyio
import pytest

from smm.mcp_data import CAPACITY_DICTIONARY, COMPETITOR_DICTIONARY, DATA_DICTIONARY, AreaError, Model
from smm.mcp_eval import get
from smm.mcp_server import build_server


@pytest.fixture(scope="module")
def m():
    return Model.load()


def test_resolve_accepts_fips_and_names(m):
    assert m.resolve("06037") == "06037"
    assert m.resolve("6037") == "06037"                       # leading zero dropped by a spreadsheet
    assert m.resolve("Kern County, CA") == "06029"
    assert m.resolve("kern, california") == "06029"
    assert m.resolve("Lincoln Parish, LA") == "22061"
    for dc in ("Washington, DC", "Washington D.C.", "DC", "District of Columbia"):
        assert m.resolve(dc) == "11001"
    assert m.resolve("Matanuska-Susitna Borough, AK") == "02170"


@pytest.mark.parametrize("bad, msg", [
    ("99999", "No county with FIPS"),
    ("Washington County", "Add the state"),
    ("Nowhere County, TX", "No county matches"),
    ("Kern County, ZZ", "Unknown state"),
    ("Baltimore, MD", "Add 'County' or 'city'"),      # Baltimore County and Baltimore city
    ("Fairfax, VA", "Add 'County' or 'city'"),
    ("Baltimore", "Add 'County' or 'city'"),          # both in Maryland, so the state wouldn't help
])
def test_resolve_errors(m, bad, msg):
    with pytest.raises(AreaError, match=msg):
        m.resolve(bad)


def test_independent_cities_are_not_hidden_by_the_county(m):
    assert m.resolve("Baltimore County, MD") == "24005"
    assert m.resolve("Baltimore city, MD") == "24510"
    assert m.resolve("Richmond city, Virginia") == "51760"
    assert m.resolve("St. Louis city, MO") == "29510"
    assert m.resolve("Carson, NV") == "32510"              # only Carson City exists, so no question to ask
    assert m.resolve("Charles City, VA") == "51036"        # a county whose name ends in "City"
    # the same pairs exist in the data, so the ambiguity is real and not an artifact of the name matcher
    for name in ("Baltimore", "Richmond", "St. Louis", "Fairfax", "Franklin", "Roanoke"):
        with pytest.raises(AreaError, match="matches 2 counties"):
            m.resolve(f"{name}, {'MD' if name == 'Baltimore' else 'MO' if name == 'St. Louis' else 'VA'}")


def test_errors_do_not_repeat_a_huge_input(m):
    for call in (lambda: m.resolve("A" * 5000), lambda: m.top_markets(state="B" * 5000),
                 lambda: m.top_markets(tier="C" * 5000)):
        with pytest.raises(AreaError) as e:
            call()
        assert len(str(e.value)) < 250 and "..." in str(e.value)


def test_top_markets_filters_and_order(m):
    r = m.top_markets("tx", "PUSH", 50)
    assert r["filters"] == {"state": "TX", "tier": "Push", "n": 50}
    rows = r["counties"]
    assert len(rows) == r["total_matching"] and rows
    assert {x["state"] for x in rows} == {"TX"} and {x["tier"] for x in rows} == {"Push"}
    assert [x["score"] for x in rows] == sorted((x["score"] for x in rows), reverse=True)
    assert m.top_markets(n=1)["counties"][0]["national_rank"] == 1


def test_top_markets_edges(m):
    hold = m.top_markets(tier="hold", n=50)
    if m.has_capacity:
        assert hold["counties"] and {c["state"] for c in hold["counties"]} <= set(m.capacity_states)
    else:
        assert hold["counties"] == [] and "capacity model" in hold["note"]
    with pytest.raises(AreaError, match="Unknown tier"):
        m.top_markets(tier="Hot")
    with pytest.raises(AreaError, match="between 1 and 50"):
        m.top_markets(n=0)
    # never returns unscored counties
    all_rows = m.top_markets(n=50)["counties"]
    assert all(x["tier"] != "Insufficient data" for x in all_rows)


def test_explain_effects_rebuild_fit_and_score(m):
    for fips in ("06037", "02170", "53047", "54059"):
        e = m.explain_area(fips)
        # fit = 0.5 x the product of each input's effect, by construction of the effect
        rebuilt = 0.5 * math.prod(i["effect_on_fit"] for i in e["inputs"])
        assert rebuilt == pytest.approx(e["fit"], abs=0.01), fips
        # score = market size x fit (fit is rounded to 3 places in the CSV)
        assert e["score"] == pytest.approx(e["market_size"]["market_hh"] * e["fit"], rel=0.01), fips
        assert sum(i["weight"] for i in e["inputs"]) == pytest.approx(1.0, abs=0.002)


def test_explain_unscored_county(m):
    e = m.explain_area("De Baca County, NM")
    assert e["tier"] == "Insufficient data" and "national_rank" not in e and "income" in e["reason"]


def test_compare(m):
    r = m.compare_areas(["King County, WA", "53047"])
    assert [c["county_fips"] for c in r["counties"]] == ["53033", "53047"]
    best = max(r["counties"], key=lambda c: c["score"])["county_fips"]     # whichever the current build scores higher
    assert r["highest_score"]["county_fips"] == best
    with pytest.raises(AreaError, match="between 2 and 5"):
        m.compare_areas(["06037"])
    with pytest.raises(AreaError, match="twice"):
        m.compare_areas(["06037", "Los Angeles County, CA"])


def test_freshness_matches_build_info(m):
    f = m.data_freshness()
    assert f["counties"] == int(m.info["counties"])
    assert sum(f["tiers"].values()) == f["counties"]
    as_of = {s["source"]: s["as_of"] for s in f["sources"]}
    assert m.info["acs_vintage"] in as_of.values() and m.info["ookla_quarter"] in as_of.values()


def test_resources(m):
    text = m.methodology()
    assert "<Value" not in text and "```sql" not in text and "$40,000" in text
    # every column the tools can return is in the data dictionary
    from smm.mcp_data import DATA_DIR
    with open(DATA_DIR / "counties" / "county_score.csv") as fh:
        header = next(csv.reader(fh))
    assert set(header) <= set(DATA_DICTIONARY) | set(COMPETITOR_DICTIONARY) | set(CAPACITY_DICTIONARY)


def test_server_lists_eight_read_only_tools_and_two_resources(m):
    server = build_server(m)

    async def go():
        tools = await server.list_tools()
        resources = await server.list_resources()
        return tools, resources

    tools, resources = anyio.run(go)
    assert sorted(t.name for t in tools) == ["compare_areas", "competitor_view", "data_freshness", "explain_area",
                                             "export_territory_list", "top_markets", "what_changed",
                                             "what_if"]
    assert all(t.annotations.read_only_hint for t in tools)
    assert sorted(str(r.uri) for r in resources) == ["smm://data-dictionary", "smm://methodology"]


def test_argument_limits_are_in_the_schema_but_errors_are_plain(m):
    server = build_server(m)

    async def go():
        tools = {t.name: t for t in await server.list_tools()}
        errors = []
        for tool, args in (("top_markets", {"n": 0}), ("top_markets", {"n": 99}), ("compare_areas", {"areas": ["06037"]})):
            try:
                await server.call_tool(tool, args)
            except Exception as exc:  # noqa: BLE001 - the SDK wraps tool errors; we only read the text
                errors.append(str(exc))
        return tools, errors

    tools, errors = anyio.run(go)
    n = tools["top_markets"].input_schema["properties"]["n"]
    areas = tools["compare_areas"].input_schema["properties"]["areas"]
    assert (n["minimum"], n["maximum"]) == (1, 50) and (areas["minItems"], areas["maxItems"]) == (2, 5)
    assert len(errors) == 3
    assert all("validation error" not in e and "pydantic" not in e for e in errors)
    assert "between 1 and 50" in errors[0] and "between 1 and 50" in errors[1] and "between 2 and 5" in errors[2]


def test_tiers_rederive_from_the_exported_rules(m):
    """The thresholds in build_info are the ones the tiers in the data were made with."""
    t, floor = m.tier_rules(), float(m.info["income_floor"])
    # percentiles are rounded to 3 decimals, so a county sitting on a cutoff may differ; those carry a note
    near = " AND ".join(f"abs({col} - {v}) >= 0.0005 + 1e-9" for col in ("score_pct", "fit_pct") for v in t.values())
    v1 = "tier_v1" if m.has_capacity else "tier"      # Hold is laid over the v1 tier afterwards
    bad = m.con.execute(f"""
        SELECT count(*) FROM county WHERE score_rank IS NOT NULL AND ({near}) AND {v1} <> CASE
          WHEN median_hh_income < {floor} THEN 'Low priority'
          WHEN score_pct >= {t['push_min_score_pct']} AND fit_pct >= {t['push_min_fit_pct']} THEN 'Push'
          WHEN score_pct >= {t['grow_min_score_pct']} AND fit_pct >= {t['grow_min_fit_pct']} THEN 'Grow'
          WHEN fit_pct >= {t['grow_any_size_fit_pct']} THEN 'Grow'
          ELSE 'Low priority' END""").fetchone()[0]
    assert bad == 0
    # a county sitting on a cutoff (if this build has one) carries the rounding note
    cuts = list(t.values())
    edge = m.con.execute("SELECT county_fips FROM county WHERE score_rank IS NOT NULL AND (" + " OR ".join(
        f"abs({col} - {v}) < 0.0005 - 1e-9" for col in ("score_pct", "fit_pct") for v in cuts) + ") LIMIT 1").fetchone()
    if edge:
        assert "cutoff" in m.explain_area(edge[0])["tier_rule"]["note"]


def test_tier_text_follows_the_thresholds(m):
    from smm import mcp_data
    rules = {"push_min_score_pct": 0.9, "push_min_fit_pct": 0.6, "grow_min_score_pct": 0.4,
             "grow_min_fit_pct": 0.2, "grow_any_size_fit_pct": 0.8}
    c = {"score_pct": 0.95, "fit_pct": 0.7, "median_hh_income": 90000, "tier": "Push"}
    assert "top 10%" in mcp_data._tier_why(c, 40000, rules) and "top 40%" in mcp_data._tier_why(c, 40000, rules)
    assert mcp_data._tier_rule(c, 40000, rules)["needs"] == {"score_pct_min": 0.9, "fit_pct_min": 0.6}
    grow = {**c, "tier": "Grow", "score_pct": 0.5, "fit_pct": 0.3}
    assert "out of the bottom 20%" in mcp_data._tier_why(grow, 40000, rules)
    any_size = {**c, "tier": "Grow", "score_pct": 0.1, "fit_pct": 0.85}
    assert mcp_data._tier_rule(any_size, 40000, rules)["rule"] == "grow_any_size"
    assert "top 20%" in mcp_data._tier_why(any_size, 40000, rules)


def test_explain_returns_the_tier_rule_and_matching_text(m):
    for area in ("06037", "53047", "Mingo County, WV", "Lincoln Parish, LA"):
        out = m.explain_area(area)
        assert out["tier_rule"]["tier"] == out["tier"] and "county" in out["tier_rule"]
    assert m.explain_area("53047")["tier_rule"]["rule"] == "none_met" or m.explain_area("53047")["tier"] != "Low priority"


def test_low_priority_text_names_the_rule_it_missed(m):
    ok = m.explain_area("53047")                               # high score, weak fit: misses Grow on fit
    assert ok["tier"] == "Low priority"
    assert "closest to Grow," in ok["why_this_tier"]
    assert f"fit percentile {ok['fit_pct']:.2f} is under 0.25" in ok["why_this_tier"]
    # a Low priority county whose fit is rounded up to the any-size cutoff (if this build has one)
    row = m.con.execute("SELECT county_fips FROM county WHERE tier = 'Low priority' AND score_rank IS NOT NULL "
                        "AND fit_pct >= ? - 0.0005 AND fit_pct < ? + 0.0005 LIMIT 1",
                        [m.tier_rules()["grow_any_size_fit_pct"]] * 2).fetchone()
    if row:
        text = m.explain_area(row[0])["why_this_tier"]
        assert "closest to Grow at any size" in text and "just under the cutoff" in text


def test_freshness_reports_the_fcc_date(m):
    assert m.data_freshness()["sources"][0]["as_of"] == m.info["fcc_as_of"]


def test_eval_path_selector():
    obj = {"a": [{"k": "x", "v": 1}, {"k": "y", "v": 2}], "b": {"c": 3}}
    assert get(obj, "a[1].v") == 2 and get(obj, "a[*].v") == [1, 2]
    assert get(obj, "a[k=y].v") == 2 and get(obj, "b.c") == 3
