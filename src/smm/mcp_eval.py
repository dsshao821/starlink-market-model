"""Run the MCP eval (evals/mcp_eval.yaml) against the real server over stdio.

    make eval                            # the committed site data
    uv run python -m smm.mcp_eval --data-dir path/to/site/sources

Starts `python -m smm.mcp_server` as a subprocess, the same way Claude Desktop does, makes each
call in the eval file, checks the answer and prints one line per question. Exits 1 if any fail.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path

import anyio
import yaml
from mcp import StdioServerParameters
from mcp.client import Client

from smm.paths import ROOT

EVAL_FILE = ROOT / "evals" / "mcp_eval.yaml"
_MISSING = object()


def get(obj, path: str):
    """Dotted path with [0], [*] and [field=value] selectors. [*] returns a list."""
    tokens = re.findall(r"[^.\[\]]+|\[[^\]]*\]", path)
    vals, many = [obj], False
    for tok in tokens:
        nxt = []
        for v in vals:
            if tok.startswith("["):
                sel = tok[1:-1]
                if not isinstance(v, list):
                    return _MISSING
                if sel == "*":
                    nxt.extend(v)
                    many = True
                elif sel.lstrip("-").isdigit():
                    i = int(sel)
                    if not -len(v) <= i < len(v):
                        return _MISSING
                    nxt.append(v[i])
                else:
                    key, _, want = sel.partition("=")
                    hit = next((x for x in v if isinstance(x, dict) and str(x.get(key)) == want), _MISSING)
                    if hit is _MISSING:
                        return _MISSING
                    nxt.append(hit)
            else:
                if not isinstance(v, dict) or tok not in v:
                    return _MISSING
                nxt.append(v[tok])
        vals = nxt
    return vals if many else vals[0]


def check(result: dict | None, error: str | None, exp: dict) -> str | None:
    """None if the expectation holds, else what went wrong."""
    if "error_contains" in exp:
        if error is None:
            return "expected an error, got a result"
        return None if exp["error_contains"] in error else f"error was: {error[:200]}"
    if error is not None:
        return f"tool error: {error[:200]}"
    path = exp["path"]
    v = get(result, path)
    if v is _MISSING:
        return f"{path} is missing"
    if "equals" in exp and v != exp["equals"]:
        return f"{path} = {v!r}, expected {exp['equals']!r}"
    if "all_equal" in exp and any(x != exp["all_equal"] for x in v):
        return f"{path} not all {exp['all_equal']!r}: {sorted(set(map(str, v)))[:5]}"
    if "length" in exp and len(v) != exp["length"]:
        return f"len({path}) = {len(v)}, expected {exp['length']}"
    if "at_least" in exp and not v >= exp["at_least"]:
        return f"{path} = {v}, expected >= {exp['at_least']}"
    if "at_most" in exp and not v <= exp["at_most"]:
        return f"{path} = {v}, expected <= {exp['at_most']}"
    if "contains" in exp and exp["contains"] not in v:
        return f"{path} doesn't contain {exp['contains']!r}: {str(v)[:150]}"
    if "sorted" in exp and list(v) != sorted(v, reverse=exp["sorted"] == "desc"):
        return f"{path} not sorted {exp['sorted']}"
    return None


async def run(cases: list[dict], data_dir: str | None) -> list[tuple[dict, list[str]]]:
    env = dict(os.environ)
    if data_dir:
        env["SMM_DATA_DIR"] = str(Path(data_dir).resolve())
    params = StdioServerParameters(command=sys.executable, args=["-m", "smm.mcp_server"], env=env, cwd=str(ROOT))
    out = []
    async with Client(params) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
        for case in cases:
            call = case["call"]
            if call["tool"] not in tools:
                out.append((case, [f"server has no tool {call['tool']}"]))
                continue
            r = await client.call_tool(call["tool"], call.get("args") or {})
            text = " ".join(getattr(c, "text", "") for c in r.content)
            result, error = (None, text) if r.is_error else (r.structured_content or json.loads(text), None)
            fails = [f for f in (check(result, error, e) for e in case["expect"]) if f]
            out.append((case, fails))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--eval-file", default=str(EVAL_FILE))
    ap.add_argument("--data-dir", help="folder with counties/county_score.csv and meta/build_info.csv")
    args = ap.parse_args(argv)
    logging.getLogger("mcp").setLevel(logging.CRITICAL)  # expected tool errors are checked below
    cases = yaml.safe_load(Path(args.eval_file).read_text())
    results = anyio.run(run, cases, args.data_dir)
    failed = 0
    for case, fails in results:
        mark = "PASS" if not fails else "FAIL"
        failed += bool(fails)
        print(f"{mark}  {case['id']:<22} {case['question']}")
        for f in fails:
            print(f"      - {f}")
    print(f"\n{len(results) - failed} of {len(results)} questions passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
