"""Check raw sources against config/contracts.yaml, and their schemas against the previous release.

A finding is a dict: {"source", "level", "kind", "message"}, where level is

- error     the build can't be trusted: a required column or configured label is missing, or the file
            is empty or far too short. smm.pipeline stops before building.
- warning   something changed that a person should look at: a column the previous release had is gone,
            or a required column's type changed.
- notice    a new column appeared. Usually harmless, listed in the rebuild report.

ACS (smm.ingest_acs checks each variable's label against the Census API) and BEAD (smm.bead finds its
columns from a list of candidates) check themselves and aren't listed here.

    uv run python -m smm.contracts     # check the files in data/raw/ against the contracts and print findings
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

import duckdb
import yaml

from smm.paths import RAW_FCC, ROOT, config

CONTRACTS = ROOT / "config" / "contracts.yaml"
ERROR, WARNING, NOTICE = "error", "warning", "notice"


def load_contracts(path: Path = CONTRACTS) -> dict:
    return yaml.safe_load(path.read_text())


def config_values(cfg: dict, keys: list[str]) -> list[str]:
    """Each entry is a dotted config key ('fcc.residential_code'), a key ending in '.*' (every value under
    it) or, when it names no config key, a literal value ('61')."""
    out = []
    for key in keys:
        node, ok = cfg, True
        parts = str(key).split(".")
        star = parts[-1] == "*"
        for p in parts[:-1] if star else parts:
            if isinstance(node, dict) and p in node:
                node = node[p]
            else:
                ok = False
                break
        if not ok:
            out.append(str(key))
        elif star and isinstance(node, dict):
            out += [str(v) for v in node.values() if v is not None]
        elif node is not None and not isinstance(node, (dict, list)):
            out.append(str(node))
    return out


def resolve_paths(spec: dict, cfg: dict, raw_fcc: Path = RAW_FCC, root: Path = ROOT) -> dict[str, list[Path]]:
    """{label: files}. One label per state for per_state contracts, else one for the contract."""
    fmt = {"raw_fcc": str(raw_fcc), "ookla_year": cfg["ookla"]["year"], "ookla_quarter": cfg["ookla"]["quarter"]}
    states = [s.upper() for s in cfg["capacity"]["states"]] if spec.get("per_state") else [None]
    out = {}
    for st in states:
        pattern = spec["path"].format(**fmt, state=st or "")
        if not Path(pattern).is_absolute():
            pattern = str(root / pattern)
        files = sorted(Path(p) for p in glob.glob(pattern))
        out[st or ""] = files
    return out


def _reader(fmt: str, files: list[Path], typed: bool = False) -> str:
    """A DuckDB table function over the files. CSVs are read as text (typed=True infers types from a sample,
    for the fingerprint only) with the quote and escape set, because the FCC quotes only some fields and
    sniffing a sample can miss a quote that first shows up deep in a file (as smm.locations does)."""
    paths = ", ".join("'" + str(f).replace("'", "''") + "'" for f in files)
    if fmt == "parquet":
        return f"read_parquet([{paths}], union_by_name = true)"
    types = "sample_size = 20480" if typed else "all_varchar = true"
    return f"read_csv([{paths}], union_by_name = true, header = true, quote = '\"', escape = '\"', {types})"


def fingerprint(con: duckdb.DuckDBPyConnection, fmt: str, files: list[Path], count_rows: bool = True) -> dict:
    """Columns with the types inferred from a sample, the row count and the files' total size."""
    cols = con.execute(f"DESCRIBE SELECT * FROM {_reader(fmt, files, typed=True)}").fetchall()
    fp = {"columns": [[c[0], c[1]] for c in cols], "files": len(files),
          "bytes": sum(f.stat().st_size for f in files)}
    if count_rows:
        fp["rows"] = con.execute(f"SELECT count(*) FROM {_reader(fmt, files)}").fetchone()[0]
    return fp


def check_source(name: str, spec: dict, cfg: dict, files: list[Path], con: duckdb.DuckDBPyConnection,
                 label: str = "") -> tuple[list[dict], dict | None]:
    """Findings and the fingerprint for one source (one state of a per-state source)."""
    src = f"{name}[{label}]" if label else name
    if not files:
        return [{"source": src, "level": ERROR, "kind": "missing_file",
                 "message": f"No file at {spec['path']} ({spec.get('description', name)})."}], None
    findings = []
    fp = fingerprint(con, spec.get("format", "csv"), files)
    have = {c for c, _ in fp["columns"]}
    missing = [c for c in spec.get("required", []) if c not in have]
    if missing:
        findings.append({"source": src, "level": ERROR, "kind": "missing_column",
                         "message": f"Missing required columns {missing}. Found: {sorted(have)}"})
    for col, keys in (spec.get("values") or {}).items():
        if col not in have:
            continue
        wanted = config_values(cfg, keys)
        present = {str(r[0]) for r in con.execute(
            f"SELECT DISTINCT CAST(\"{col}\" AS VARCHAR) FROM {_reader(spec.get('format', 'csv'), files)}").fetchall()}
        absent = [v for v in wanted if v not in present]
        if absent:
            sample = sorted(v for v in present if v)[:20]
            findings.append({"source": src, "level": ERROR, "kind": "missing_value",
                             "message": f"{col} has no {absent}; config/weights.yaml expects them. "
                                        f"Values found: {sample}"})
    if fp.get("rows", 0) < int(spec.get("min_rows", 1)):
        findings.append({"source": src, "level": ERROR, "kind": "row_count",
                         "message": f"Only {fp.get('rows', 0):,} rows (at least {int(spec.get('min_rows', 1)):,} "
                                    "expected): a cut-off or empty download?"})
    return findings, fp


def schema_drift(source: str, previous: dict | None, current: dict | None, required: list[str]) -> list[dict]:
    """Compare two fingerprints of the same source from different releases."""
    if not previous or not current:
        return []
    prev, cur = dict(map(tuple, previous["columns"])), dict(map(tuple, current["columns"]))
    out = []
    added = sorted(set(cur) - set(prev))
    removed = sorted(set(prev) - set(cur))
    if added:
        out.append({"source": source, "level": NOTICE, "kind": "new_column",
                    "message": f"New columns since the previous release: {added}"})
    if removed:
        level = ERROR if set(removed) & set(required) else WARNING
        out.append({"source": source, "level": level, "kind": "removed_column",
                    "message": f"Columns gone since the previous release: {removed}"})
    changed = sorted(c for c in set(prev) & set(cur) if prev[c] != cur[c])
    if changed:
        level = WARNING if set(changed) & set(required) else NOTICE
        out.append({"source": source, "level": level, "kind": "type_change",
                    "message": "Inferred types changed: " + ", ".join(f"{c} {prev[c]} -> {cur[c]}" for c in changed)})
    return out


def check_all(cfg: dict, raw_fcc: Path = RAW_FCC, root: Path = ROOT, previous: dict | None = None,
              include_capacity: bool = True, contracts: dict | None = None) -> tuple[list[dict], dict]:
    """Every contract. previous is the previous release's {source: fingerprint}. Returns (findings, fingerprints)."""
    contracts = contracts if contracts is not None else load_contracts()
    previous = previous or {}
    con = duckdb.connect()
    findings, fps = [], {}
    for name, spec in contracts.items():
        if spec.get("capacity_only") and not include_capacity:
            continue
        for label, files in resolve_paths(spec, cfg, raw_fcc, root).items():
            key = f"{name}[{label}]" if label else name
            f, fp = check_source(name, spec, cfg, files, con, label)
            findings += f
            if fp:
                fps[key] = fp
                findings += schema_drift(key, previous.get(key), fp, spec.get("required", []))
    return findings, fps


def summarize(findings: list[dict]) -> str:
    if not findings:
        return "Every source matches its contract."
    icon = {ERROR: "ERROR", WARNING: "warning", NOTICE: "notice"}
    order = {ERROR: 0, WARNING: 1, NOTICE: 2}
    return "\n".join(f"- {icon[f['level']]}: {f['source']}: {f['message']}"
                     for f in sorted(findings, key=lambda f: (order[f["level"]], f["source"])))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the raw files against config/contracts.yaml.")
    ap.add_argument("--no-capacity", action="store_true", help="skip the state location files")
    ap.add_argument("--previous", type=Path, help="a release manifest.json to compare schemas with")
    args = ap.parse_args(argv)
    prev = json.loads(args.previous.read_text()).get("fingerprints") if args.previous else None
    findings, _ = check_all(config(), previous=prev, include_capacity=not args.no_capacity)
    print(summarize(findings))
    return 1 if any(f["level"] == ERROR for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
