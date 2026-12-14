"""Weekend 4: the MCP server's queries, on the committed site data (the real build)."""
import csv
import math

import anyio
import pytest

from smm.mcp_data import DATA_DICTIONARY, AreaError, Model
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
    assert m.resolve("Matanuska-Susitna Borough, AK") == "02170"


@pytest.mark.parametrize("bad, msg", [
    ("99999", "No county with FIPS"),
    ("Washington County", "Add the state"),
    ("Nowhere County, TX", "No county matches"),
    ("Kern County, ZZ", "Unknown state"),
    ("Baltimore, MD", "Add 'County' or 'city'"),      # Baltimore County and Baltimore city
    ("Fairfax, VA", "Add 'County' or 'city'"),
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
    assert m.top_markets(tier="hold")["counties"] == []
    assert "capacity model" in m.top_markets(tier="Hold")["note"]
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
    assert r["highest_score"]["county_fips"] == "53033"
    with pytest.raises(AreaError, match="between 2 and 5"):
        m.compare_areas(["06037"])
    with pytest.raises(AreaError, match="twice"):
        m.compare_areas(["06037", "Los Angeles County, CA"])


def test_freshness_matches_build_info(m):
    f = m.data_freshness()
    assert f["counties"] == int(m.info["counties"])
    assert sum(f["tiers"].values()) == f["counties"]
    assert [s["as_of"] for s in f["sources"]][1:] == [m.info["acs_vintage"], m.info["ookla_quarter"]]


def test_resources(m):
    text = m.methodology()
    assert "<Value" not in text and "```sql" not in text and "$40,000" in text
    # every column the tools can return is in the data dictionary
    from smm.mcp_data import DATA_DIR
    with open(DATA_DIR / "counties" / "county_score.csv") as fh:
        header = next(csv.reader(fh))
    assert set(header) <= set(DATA_DICTIONARY)


def test_server_lists_four_read_only_tools_and_two_resources(m):
    server = build_server(m)

    async def go():
        tools = await server.list_tools()
        resources = await server.list_resources()
        return tools, resources

    tools, resources = anyio.run(go)
    assert sorted(t.name for t in tools) == ["compare_areas", "data_freshness", "explain_area", "top_markets"]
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


def test_freshness_reports_the_fcc_date(m):
    assert m.data_freshness()["sources"][0]["as_of"] == "2026-06-30"


def test_eval_path_selector():
    obj = {"a": [{"k": "x", "v": 1}, {"k": "y", "v": 2}], "b": {"c": 3}}
    assert get(obj, "a[1].v") == 2 and get(obj, "a[*].v") == [1, 2]
    assert get(obj, "a[k=y].v") == 2 and get(obj, "b.c") == 3
