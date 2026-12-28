"""Weekend 8: the sensitivity table, on the committed build and on the made-up capacity world."""
import csv

import pytest

import capacity_world as world
from smm import sensitivity
from smm.mcp_data import DATA_DIR, AreaError, Model


@pytest.fixture(scope="module")
def committed():
    return Model.load(DATA_DIR)


@pytest.fixture(scope="module")
def old(tmp_path_factory):
    return Model.load(world.pre_capacity_dir(tmp_path_factory.mktemp("old_site")))


@pytest.fixture(scope="module")
def cap(tmp_path_factory):
    return Model.load(world.site_data_dir(tmp_path_factory.mktemp("cap_site")))


def _read(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def test_committed_tables_match_the_committed_build(committed, tmp_path):
    """The site's write-up quotes these files, so they must come from the build next to them.
    After a rebuild, `make sensitivity` writes them again."""
    (tmp_path / "meta").mkdir()
    for p in sensitivity.write(sensitivity.run(committed), tmp_path):
        assert _read(p) == _read(DATA_DIR / "meta" / p.name), (
            f"{p.name} is out of date with the committed build: run `make sensitivity` and commit it")


def test_scenarios_cover_every_input_both_ways(old, cap):
    s = sensitivity.scenarios(old)
    assert len(s) == 2 * (len(old.inputs) + 1)            # fit weights and the urban weight, no capacity
    assert {x["group"] for x in s} == {"Fit weight", "Market size"}
    s = sensitivity.scenarios(cap)
    assert len(s) == 2 * (len(cap.inputs) + 1 + len(sensitivity.CAPACITY_LABELS))
    need = [x for x in s if x["input"] == "Need weight"]
    assert [x["change"] for x in need] == ["-20%", "+20%"]
    assert [x["scenario_value"] for x in need] == pytest.approx([0.36, 0.54])
    ceiling = [x for x in s if x["input"].startswith("Cell capacity")]
    assert [x["params"].ceiling_subscribers_per_cell for x in ceiling] == pytest.approx([91.2, 136.8])


def test_a_zero_step_changes_nothing(cap):
    r = sensitivity.run(cap, step=0.0, draws=3)
    for row in r["scenarios"]:
        assert row["top_kept"] == row["top_kept_min"] == 25
        assert row["tier_changes"] == 0 and row["top_dropped"] == "" and row["top_added"] == ""
    assert all(t["worst_rank"] == t["build_rank"] and t["draws_kept"] == 3 for t in r["top"])


def test_results_are_repeatable(old):
    a = sensitivity.run(old, draws=5)
    b = sensitivity.run(old, draws=5)
    assert a == b
    assert a["scenarios"][-1]["group"] == "All at once"
    assert len(a["top"]) == 25 and [t["build_rank"] for t in a["top"]] == sorted(t["build_rank"] for t in a["top"])


def test_hold_moves_with_the_cell_capacity(cap):
    rows = {(r["input"], r["change"]): r for r in sensitivity.run(cap, draws=0)["scenarios"]}
    lower = rows[("Cell capacity (subscribers per cell)", "-20%")]["hold"]
    higher = rows[("Cell capacity (subscribers per cell)", "+20%")]["hold"]
    assert lower >= higher


def test_urban_weight_rescales_market_size(old):
    bw = {k: float(old.info[wcol]) for k, _, wcol, _ in old.inputs}
    base = old._recompute(bw, None)
    assert old._recompute(bw, None, float(old.info["urban_weight"])) == base
    full = old._recompute(bw, None, 1.0)
    la = "06037"   # mostly urban unserved homes: counting them fully raises its score about threefold
    assert full[la]["score"] > 2.5 * base[la]["score"]
    with pytest.raises(AreaError, match="between 0 and 1"):
        old._recompute(bw, None, 1.5)


def test_report_names_what_drops_out(committed):
    text = sensitivity.report(sensitivity.run(committed, draws=0))
    assert "| Need weight | -20% |" in text and "Top 25 counties" in text


def test_methodology_resource_fills_in_the_sensitivity_section(committed):
    text = committed.methodology()
    section = text[text.index("## How robust is it"):]
    assert "<Value" not in text and "<DataTable" not in text
    assert "keeps at least 24 of the top 25" in section
    assert "| Need weight | -20% |" in section and "| Every weight and assumption above |" in section
