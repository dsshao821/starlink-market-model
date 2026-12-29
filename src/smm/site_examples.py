"""Precomputed MCP answers for the site's homepage.

    make site-examples        # after `make site-data`; commit the JSON and the GIF copy it writes

The MCP server runs only on your own computer, so the homepage shows what it says instead: a few
questions, each sent to the real server over stdio (the way Claude Desktop starts it) against the
committed site data, with the tool's own output, lightly trimmed. Every sentence in an answer is
copied from a field of the tool's output; nothing is written by hand or by a model.

Writes:
- site/components/mcpExamples.json   the questions, the tool calls, the answers and the trimmed output
- site/static/mcp-demo.gif           a copy of docs/mcp-demo.gif, so the site can show the recording

Each question names the tier it expects. If a rebuild moves a county out of that tier, this stops
with an error, because the question would no longer be true: pick another county, or reword it.
tests/test_site_examples.py fails while the committed JSON or GIF is out of step with the build.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from pathlib import Path

import anyio
from mcp import StdioServerParameters
from mcp.client import Client

from smm.paths import ROOT

EXAMPLES_JSON = ROOT / "site" / "components" / "mcpExamples.json"
GIF_SRC = ROOT / "docs" / "mcp-demo.gif"
GIF_SITE = ROOT / "site" / "static" / "mcp-demo.gif"

# question, tool call, and the tier the question assumes (checked on every run)
QUESTIONS = [
    {"question": "Why is Okanogan County, WA only Low priority?",
     "tool": "explain_area", "args": {"area": "Okanogan County, WA"}, "expect_tier": "Low priority"},
    {"question": "Clark County, WA scores near the top. Why is it Hold instead of Push?",
     "tool": "explain_area", "args": {"area": "Clark County, WA"}, "expect_tier": "Hold"},
    {"question": "Why does Matanuska-Susitna Borough, AK rank so high?",
     "tool": "explain_area", "args": {"area": "Matanuska-Susitna Borough, AK"}, "expect_tier": "Push"},
    {"question": "Is Webster County, MO a conversion target, and who does Starlink compete with there?",
     "tool": "competitor_view", "args": {"area": "Webster County, MO"}, "expect_tier": "Push"},
]

# the one raw value shown next to each input in the explain_area table: (key, label, format)
HEADLINE_RAW = {
    "Need": ("share_without_terrestrial_100_20", "homes without terrestrial 100/20", "pct"),
    "Ability to pay": ("median_hh_income", "median household income", "usd"),
    "Headroom": ("satellite_share", "households on satellite", "pct"),
    "Competition": ("competitive_pressure", "competitive pressure", "num"),
}


def fmt(v, kind: str) -> str:
    if kind == "pct":
        return f"{v:.0%}" if v >= 0.1 or v == 0 else f"{v:.1%}"
    if kind == "usd":
        return f"${v:,.0f}"
    return f"{v:g}"


def sentences(text: str) -> list[str]:
    """Split a tool's reason string into its sentences (they end in '. ' and never contain one)."""
    parts = [p.strip() for p in text.split(". ") if p.strip()]
    return [p if p.endswith(".") else p + "." for p in parts]


def call_text(tool: str, args: dict) -> str:
    return f"{tool}(" + ", ".join(f"{k}={json.dumps(v)}" for k, v in args.items()) + ")"


def from_explain(r: dict) -> dict:
    answer = [r["why_this_tier"], r["how_the_score_is_made"]]
    # the reason's sentences beyond "Strongest input ... Weakest ..." (the table shows those)
    answer += [s for s in sentences(r["reason"]) if s.startswith(("It is a conversion target", "Window closing"))]
    cap = r.get("capacity") or {}
    if not cap.get("modelled") and cap.get("note"):
        answer.append(cap["note"])
    rows = []
    for i in r["inputs"]:
        key, label, kind = HEADLINE_RAW[i["input"]]
        raw = i["raw"].get(key)
        rows.append([i["input"], f"{i['percentile']:.0%}", f"{i['weight']:.2f}",
                     "" if raw is None else f"{fmt(raw, kind)} {label}", i["effect"]])
    trimmed = {k: r[k] for k in ("county_name", "tier", "national_rank", "score", "fit", "fit_pct",
                                 "score_pct", "why_this_tier", "conversion_target") if k in r}
    trimmed["inputs"] = [{k: i[k] for k in ("input", "percentile", "weight", "effect_on_fit", "raw")}
                         for i in r["inputs"]]
    if cap.get("modelled"):
        trimmed["capacity"] = {k: cap[k] for k in ("hold_share", "hexes", "hold_hexes", "unserved_locations")}
        trimmed["capacity"]["hexes_over_ceiling (largest 2)"] = cap["hexes_over_ceiling"][:2]
        trimmed["capacity"]["bead"] = cap["bead"]
        trimmed["capacity"]["window_closing"] = cap["window_closing"]["flag"]
        trimmed["capacity"]["assumptions_note"] = cap["assumptions"]["note"]
    elif cap:
        trimmed["capacity"] = cap
    return {
        "county": r["county_name"], "tier": r["tier"], "national_rank": r["national_rank"],
        "answer": answer,
        "table": {"columns": ["Input", "Percentile", "Weight", "Value", "Effect"], "rows": rows},
        "output": trimmed,
    }


def from_competitors(r: dict) -> dict:
    ct, cp, pr = r["conversion_target"], r["competitive_pressure"], r["providers"]
    answer = [
        f"Conversion target: {'yes' if ct['flag'] else 'no'}. {ct['why']}",
        f"Competition input: {cp['effect']} (competitive pressure {cp['value']:g}, percentile {cp['percentile']:.2f}; "
        f"{cp['percentile_note'].rstrip('.')}).",
        "Largest terrestrial providers: " + ", ".join(
            f"{p['provider']} ({p['share_of_homes']:.0%} of homes)" for p in pr["terrestrial"][:4]) + ".",
        "Satellite providers: " + ", ".join(f"{p['provider']} ({p['kind']})" for p in pr["satellite"]) + ".",
    ]
    tech = r["technologies_at_100_20"]
    rows = [[label, f"{tech[k]:.0%}"] for k, label in (
        ("cable", "Cable"), ("fiber", "Fiber"), ("fixed_wireless", "Fixed wireless"),
        ("cable_or_fiber", "Cable or fiber"), ("any_terrestrial", "Any terrestrial"))]
    trimmed = {k: r[k] for k in ("county_name", "tier", "national_rank", "technologies_at_100_20",
                                 "competitive_pressure", "conversion_target", "caveats")}
    trimmed["providers"] = {"terrestrial_count": pr["terrestrial_count"],
                            "terrestrial (largest 5)": pr["terrestrial"][:5],
                            "wireless_carriers": pr["wireless_carriers"], "satellite": pr["satellite"]}
    return {
        "county": r["county_name"], "tier": r["tier"], "national_rank": r["national_rank"],
        "answer": answer,
        "table": {"columns": ["Homes offered 100/20 by", "Share"], "rows": rows},
        "output": trimmed,
    }


BUILDERS = {"explain_area": from_explain, "competitor_view": from_competitors}


async def ask_all(data_dir: str | None) -> tuple[list[dict], dict]:
    env = dict(os.environ)
    if data_dir:
        env["SMM_DATA_DIR"] = str(Path(data_dir).resolve())
    params = StdioServerParameters(command=sys.executable, args=["-m", "smm.mcp_server"], env=env, cwd=str(ROOT))
    out = []
    async with Client(params) as client:
        def parse(r):
            text = " ".join(getattr(c, "text", "") for c in r.content)
            if r.is_error:
                raise SystemExit(f"the server returned an error: {text}")
            return r.structured_content or json.loads(text)

        fresh = parse(await client.call_tool("data_freshness", {}))
        for q in QUESTIONS:
            result = parse(await client.call_tool(q["tool"], q["args"]))
            if result["tier"] != q["expect_tier"]:
                raise SystemExit(f"{q['question']!r} assumes {q['expect_tier']}, but {result['county_name']} is now "
                                 f"{result['tier']}. Change the question in smm/site_examples.py.")
            out.append({"question": q["question"], "tool": q["tool"], "call": call_text(q["tool"], q["args"]),
                        **BUILDERS[q["tool"]](result)})
    return out, fresh


def build(data_dir: str | None = None) -> dict:
    examples, fresh = anyio.run(ask_all, data_dir)
    return {"built_on": fresh.get("built_on"), "examples": examples}


def render(doc: dict) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", help="folder with counties/county_score.csv and meta/build_info.csv")
    args = ap.parse_args(argv)
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    doc = build(args.data_dir)
    EXAMPLES_JSON.write_text(render(doc))
    shutil.copyfile(GIF_SRC, GIF_SITE)
    print(f"Wrote {EXAMPLES_JSON.relative_to(ROOT)} ({len(doc['examples'])} questions, build {doc['built_on']}) "
          f"and copied {GIF_SRC.relative_to(ROOT)} to {GIF_SITE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
