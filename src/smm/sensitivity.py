"""Weekend 8: how much do the results depend on the assumptions?

The plan's test: the top 25 counties should mostly survive a 20% change in each weight, and the write-up
should say plainly which results don't. This module runs that test on the committed build (the same files
the site and the MCP server read), so it needs no raw data and gives the same answer on any machine:

- One at a time: each fit weight, the urban weight and each capacity assumption is moved down and up by
  20% with everything else at the build's value.
- All at once: 200 random draws (seeded) in which every one of them moves by up to 20% at the same time.

For each scenario it counts how many of the build's top 25 stay in the top 25, which counties drop out,
how many counties change tier and the tier counts. For each top-25 county it records the worst rank it
reaches and how often it stays in the top 25.

Scores are recomputed from the published, rounded percentiles with the MCP server's what_if code
(smm.mcp_data.Model._recompute), so a county that sits right on a tier cutoff can differ from the
published tier. That drift is reported, and every scenario is compared with the recomputed build, not the
published one, so it doesn't count as a change.

    python -m smm.sensitivity            print the tables
    python -m smm.sensitivity --write    also write site/sources/meta/sensitivity.csv and sensitivity_top.csv
"""
from __future__ import annotations

import argparse
import csv
import random
import statistics
from pathlib import Path

from smm.mcp_data import DATA_DIR, Model

STEP = 0.2          # each assumption moves by 20% down and up
TOP_N = 25
DRAWS = 200         # random draws for the all-at-once check
SEED = 8            # weekend 8; fixed so the committed files can be checked against a rerun

SCENARIO_FIELDS = ["group", "input", "change", "build_value", "scenario_value", "top_kept", "top_kept_min",
                   "top_dropped", "top_added", "rank_1", "tier_changes", "tier_change_share",
                   "push", "grow", "hold", "low_priority"]
TOP_FIELDS = ["build_rank", "county_fips", "county_name", "state", "tier", "worst_rank", "worst_scenario",
              "scenarios_kept", "scenarios", "draws_kept", "draws"]
CAPACITY_LABELS = {
    "ceiling_subscribers_per_cell": "Cell capacity (subscribers per cell)",
    "take_rate_unserved": "Take rate, homes without terrestrial 100/20",
    "take_rate_served": "Take rate, homes with terrestrial 100/20",
    "hold_min_share": "Hold rule (share of unserved homes in full cells)",
}


def _top(table: dict, n: int) -> list[str]:
    return sorted(table, key=lambda f: (table[f]["rank"], f))[:n]


def _counts(table: dict) -> dict:
    out = {"Push": 0, "Grow": 0, "Hold": 0, "Low priority": 0}
    for c in table.values():
        out[c["tier"]] = out.get(c["tier"], 0) + 1
    return out


def _fmt(v: float) -> str:
    return f"{v:g}" if abs(v) >= 1 else f"{round(v, 4):g}"


def scenarios(m: Model, step: float = STEP) -> list[dict]:
    """The one-at-a-time scenarios: a name, the build value, the scenario value and what to recompute."""
    bw = {k: float(m.info[wcol]) for k, _, wcol, _ in m.inputs}
    labels = {k: label for k, _, _, label in m.inputs}
    bp = m.build_params() if m.has_capacity else None
    uw = float(m.info["urban_weight"])
    out = []
    for sign, mult in ((-1, 1 - step), (1, 1 + step)):
        change = f"{'+' if sign > 0 else '-'}{round(step * 100):g}%"
        for k in bw:
            w = dict(bw)
            w[k] = bw[k] * mult
            out.append({"group": "Fit weight", "input": f"{labels[k]} weight", "change": change,
                        "build_value": bw[k], "scenario_value": w[k], "weights": w, "params": bp, "urban": None})
        out.append({"group": "Market size", "input": "Urban weight", "change": change,
                    "build_value": uw, "scenario_value": min(1.0, uw * mult), "weights": bw, "params": bp,
                    "urban": min(1.0, uw * mult)})
        if bp is not None:
            for k, label in CAPACITY_LABELS.items():
                v = min(1.0, getattr(bp, k) * mult) if k != "ceiling_subscribers_per_cell" else getattr(bp, k) * mult
                out.append({"group": "Capacity assumption", "input": label, "change": change,
                            "build_value": getattr(bp, k), "scenario_value": v, "weights": bw,
                            "params": bp.with_(**{k: v}), "urban": None})
    order = {"Fit weight": 0, "Market size": 1, "Capacity assumption": 2}
    return sorted(out, key=lambda s: (order[s["group"]], s["input"], s["change"].startswith("+")))


def run(m: Model, step: float = STEP, top_n: int = TOP_N, draws: int = DRAWS, seed: int = SEED) -> dict:
    bw = {k: float(m.info[wcol]) for k, _, wcol, _ in m.inputs}
    bp = m.build_params() if m.has_capacity else None
    base = m._recompute(bw, bp)
    published = dict(m.con.execute("SELECT county_fips, tier FROM county WHERE score_rank IS NOT NULL").fetchall())
    drift = sorted(f for f in base if base[f]["tier"] != published.get(f))
    base_top = _top(base, top_n)
    base_set = set(base_top)
    name = {f: base[f]["county_name"] for f in base}

    worst = {f: (base[f]["rank"], "build") for f in base_top}
    kept_in = {f: 0 for f in base_top}
    rows = []
    scen = scenarios(m, step)
    for s in scen:
        new = m._recompute(s["weights"], s["params"], s["urban"])
        top = _top(new, top_n)
        for f in base_top:
            if new[f]["rank"] > worst[f][0]:
                worst[f] = (new[f]["rank"], f"{s['input']} {s['change']}")
            kept_in[f] += f in top
        changed = sum(1 for f in base if base[f]["tier"] != new[f]["tier"])
        counts = _counts(new)
        kept = len(base_set & set(top))
        rows.append({
            "group": s["group"], "input": s["input"], "change": s["change"],
            "build_value": _fmt(s["build_value"]), "scenario_value": _fmt(s["scenario_value"]),
            "top_kept": kept, "top_kept_min": kept,
            "top_dropped": "; ".join(name[f] for f in base_top if f not in top),
            "top_added": "; ".join(name[f] for f in top if f not in base_set),
            "rank_1": name[top[0]], "tier_changes": changed, "tier_change_share": round(changed / len(base), 3),
            "push": counts["Push"], "grow": counts["Grow"], "hold": counts["Hold"],
            "low_priority": counts["Low priority"],
        })

    # all at once: every weight and assumption moves by up to `step`, independently, in each draw
    rng = random.Random(seed)
    draw_kept, draw_changes, draw_counts, rank1 = [], [], [], {}
    draws_kept_in = {f: 0 for f in base_top}
    caps = list(CAPACITY_LABELS) if bp is not None else []
    for _ in range(draws):
        w = {k: v * rng.uniform(1 - step, 1 + step) for k, v in bw.items()}
        uw = min(1.0, float(m.info["urban_weight"]) * rng.uniform(1 - step, 1 + step))
        p = None
        if bp is not None:
            ch = {}
            for k in caps:
                v = getattr(bp, k) * rng.uniform(1 - step, 1 + step)
                ch[k] = v if k == "ceiling_subscribers_per_cell" else min(1.0, v)
            p = bp.with_(**ch)
        new = m._recompute(w, p, uw)
        top = _top(new, top_n)
        for f in base_top:
            draws_kept_in[f] += f in top
        draw_kept.append(len(base_set & set(top)))
        draw_changes.append(sum(1 for f in base if base[f]["tier"] != new[f]["tier"]))
        draw_counts.append(_counts(new))
        rank1[top[0]] = rank1.get(top[0], 0) + 1
    if draws:
        med_changes = int(statistics.median(draw_changes))
        rows.append({
            "group": "All at once", "input": "Every weight and assumption above",
            "change": f"random, up to {round(step * 100):g}% each way, {draws} draws",
            "build_value": "", "scenario_value": "",
            "top_kept": int(statistics.median(draw_kept)), "top_kept_min": min(draw_kept),
            "top_dropped": "; ".join(name[f] for f in base_top if draws_kept_in[f] < draws),
            "top_added": "",
            "rank_1": "; ".join(f"{name[f]} ({n} of {draws})"
                                for f, n in sorted(rank1.items(), key=lambda kv: (-kv[1], kv[0]))),
            "tier_changes": med_changes, "tier_change_share": round(med_changes / len(base), 3),
            **{col: int(statistics.median(c[t] for c in draw_counts))
               for col, t in (("push", "Push"), ("grow", "Grow"), ("hold", "Hold"), ("low_priority", "Low priority"))},
        })

    top_rows = [{
        "build_rank": base[f]["rank"], "county_fips": f, "county_name": name[f], "state": base[f]["state"],
        "tier": base[f]["tier"], "worst_rank": worst[f][0], "worst_scenario": worst[f][1],
        "scenarios_kept": kept_in[f], "scenarios": len(scen),
        "draws_kept": draws_kept_in[f], "draws": draws,
    } for f in base_top]
    return {"scenarios": rows, "top": top_rows, "drift": drift, "scored": len(base),
            "build_counts": _counts(base), "top_n": top_n, "draws": draws, "step": step}


def write(result: dict, data_dir: Path = DATA_DIR) -> list[Path]:
    paths = []
    for fname, rows, fields in (("sensitivity.csv", result["scenarios"], SCENARIO_FIELDS),
                                ("sensitivity_top.csv", result["top"], TOP_FIELDS)):
        path = Path(data_dir) / "meta" / fname
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        paths.append(path)
    return paths


def report(result: dict) -> str:
    n = result["top_n"]
    bc = result["build_counts"]
    lines = [f"Build (recomputed): Push {bc['Push']}, Grow {bc['Grow']}, Hold {bc['Hold']}, "
             f"Low priority {bc['Low priority']} of {result['scored']} scored counties."]
    if result["drift"]:
        lines.append(f"{len(result['drift'])} county sits on a tier cutoff, so its recomputed tier differs from the "
                     f"published one ({', '.join(result['drift'])}); scenarios are compared with the recomputed build.")
    lines += ["", f"| Input | Change | Value | Top {n} kept | Dropped out | Counties changing tier | "
                  "Push | Grow | Hold |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in result["scenarios"]:
        value = f"{r['build_value']} -> {r['scenario_value']}" if r["build_value"] != "" else ""
        kept = (f"{r['top_kept']} (min {r['top_kept_min']})" if r["top_kept"] != r["top_kept_min"]
                else str(r["top_kept"]))
        lines.append(f"| {r['input']} | {r['change']} | {value} | {kept} | {r['top_dropped'] or '-'} | "
                     f"{r['tier_changes']} ({r['tier_change_share']:.1%}) | {r['push']} | {r['grow']} | {r['hold']} |")
    lines += ["", f"Top {n} counties: worst rank in any one-at-a-time scenario, and share of random draws in the top {n}",
              "", "| Rank | County | Worst rank | Kept in scenarios | Kept in draws |", "| --- | --- | --- | --- | --- |"]
    for t in result["top"]:
        share = f"{t['draws_kept']} of {t['draws']}" if t["draws"] else ""
        lines.append(f"| {t['build_rank']} | {t['county_name']} | {t['worst_rank']} | "
                     f"{t['scenarios_kept']} of {t['scenarios']} | {share} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true", help="write the two CSVs the site reads")
    args = ap.parse_args()
    m = Model.load()
    result = run(m)
    print(report(result))
    if args.write:
        for p in write(result):
            print(f"Wrote {p}")


if __name__ == "__main__":
    main()
