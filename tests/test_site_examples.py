"""The homepage's MCP example answers (smm.site_examples), asked of the real server over stdio on the
committed site data. The site workflow makes the same calls right before each build, so a failure here
is a failure there: a rebuild that moves a county out of the tier its question assumes shows up in the
pull request, before anything deploys."""
import json

import pytest

from smm.site_examples import QUESTIONS, build, main, render


@pytest.fixture(scope="module")
def doc():
    return build()


def test_every_question_is_answered(doc):
    assert [e["question"] for e in doc["examples"]] == [q["question"] for q in QUESTIONS]
    for e, q in zip(doc["examples"], QUESTIONS):
        if "expect_tier" in q:
            assert e["tier"] == q["expect_tier"]
        assert e["answer"] and all(isinstance(s, str) and s for s in e["answer"])
        assert e["table"]["rows"] and all(len(r) == len(e["table"]["columns"]) for r in e["table"]["rows"])
    assert doc["built_on"]


def test_examples_show_more_than_one_tool(doc):
    assert len({e["tool"] for e in doc["examples"]}) >= 3


def test_what_if_doubles_this_builds_ceiling(doc):
    e = next(e for e in doc["examples"] if e["tool"] == "what_if")
    ceil = e["output"]["changes"]["capacity"]["ceiling_subscribers_per_cell"]
    assert ceil["scenario"] == 2 * ceil["build"]
    assert f"ceiling_subscribers_per_cell={ceil['scenario']:g}" in e["call"]


def test_render_is_stable_json(doc):
    assert json.loads(render(doc)) == doc


def test_empty_mode_writes_no_examples(tmp_path, monkeypatch):
    import smm.site_examples as se
    out = tmp_path / "mcpExamples.json"
    monkeypatch.setattr(se, "EXAMPLES_JSON", out)
    monkeypatch.setattr(se, "ROOT", tmp_path)
    main(["--empty"])
    assert json.loads(out.read_text()) == {"built_on": None, "examples": []}
