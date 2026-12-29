"""The homepage's precomputed MCP answers (site/components/mcpExamples.json) match what the real
server says on the committed site data, and the site's copy of the demo GIF matches docs/."""
import json

from smm.site_examples import EXAMPLES_JSON, GIF_SITE, GIF_SRC, QUESTIONS, build, render


def test_committed_examples_match_the_server():
    fresh = build()
    committed = EXAMPLES_JSON.read_text()
    assert render(fresh) == committed, (
        "site/components/mcpExamples.json is out of step with the build: run `make site-examples` and commit it")


def test_every_question_is_answered_with_its_expected_tier():
    doc = json.loads(EXAMPLES_JSON.read_text())
    assert [e["question"] for e in doc["examples"]] == [q["question"] for q in QUESTIONS]
    for e, q in zip(doc["examples"], QUESTIONS):
        assert e["tier"] == q["expect_tier"]
        assert e["answer"] and all(isinstance(s, str) and s for s in e["answer"])
        assert all(len(row) == len(e["table"]["columns"]) for row in e["table"]["rows"])


def test_site_gif_is_the_docs_gif():
    assert GIF_SITE.read_bytes() == GIF_SRC.read_bytes(), "run `make site-examples` to copy docs/mcp-demo.gif"
