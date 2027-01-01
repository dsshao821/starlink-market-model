"""The automated rebuild: every step from the source downloads to the site data, one FCC release at a time.

Each FCC release is a partition. A run builds it in its own folder,

    build/release=<fcc as-of>/
        raw/fcc/      the FCC downloads (never published: location ids are licensed through CostQuest)
        processed/    every intermediate file
        overlay.yaml  the release's settings merged over config/weights.yaml (fcc.as_of, acs.vintage, ookla)
        out/          the partition to publish: allowlisted derived outputs, manifest.json and report.md

and the rebuild workflow (.github/workflows/rebuild.yml) commits out/ to the data-builds branch as
releases/release=<fcc as-of>/. Steps run as `python -m smm.<step>` with SMM_RAW_FCC, SMM_PROCESSED and
SMM_CONFIG_OVERLAY pointing at the release's folders (smm.paths), so each step is the same code `make` runs.

Three kinds of run:

- latest     the newest release of every source (FCC, ACS, Ookla), with the capacity model, exported to the
             site data in site/ and written into config/weights.yaml. The workflow opens a PR with them.
- config     the release config/weights.yaml names: a reproducibility check of the committed build (on PRs).
- a date     an older FCC release, county layer only (backfill). ACS and Ookla are the releases that were
             out on that date. There is no CelesTrak snapshot from back then, so no capacity model.

Before building, every raw source is checked against config/contracts.yaml and its schema compared with
the previous build's (smm.contracts). After building, the outputs are checked (county count, tier swings
against the previous build). An error stops the run and writes build/alert.md for the workflow's issue.

A run whose inputs, settings and code all hash the same as the published partition's is skipped
(status "unchanged"); --force builds it anyway. Publishing replaces the partition whole, so running a
release twice never leaves a mix of two builds.

    uv run --env-file .env python -m smm.pipeline plan --release latest       # what would be built, from where
    uv run --env-file .env python -m smm.pipeline run --release config        # the committed build, locally
    uv run --env-file .env python -m smm.pipeline run --release 2025-12-31    # backfill one release
    uv run python -m smm.pipeline staleness                                   # sources that stopped publishing
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import duckdb
import yaml

from smm import contracts
from smm.paths import CONFIG, ROOT, config, deep_merge

BUILD_DIR = ROOT / "build"
SITE_SCORE_CSV = ROOT / "site" / "sources" / "counties" / "county_score.csv"
CELESTRAK_DIR = ROOT / "data" / "celestrak"
PIPELINE_VERSION = 1

# processed file -> name in the published partition. Only these leave the runner. Never add a file with
# location ids (locations_*.parquet, bead_locations.parquet) or raw tiles (ookla_tiles_us.parquet).
PUBLISH = {
    "county_base.parquet": "county_base.parquet",
    "county_competitors.parquet": "county_competitors.parquet",
    "county_providers.parquet": "county_providers.parquet",
    "ookla_county.parquet": "ookla_county.parquet",
    "county_score_v1.parquet": "county_score.parquet",
    "county_capacity.parquet": "county_capacity.parquet",
    "hex_capacity.parquet": "hex_capacity.parquet",
    "capacity_meta.json": "capacity_meta.json",
}
FORBIDDEN_COLUMNS = {"location_id", "bsl_id", "quadkey"}

# quality thresholds against the previous build of the same or the latest earlier release
MAX_COUNTY_CHANGE = 10          # counties gained or lost
MAX_TIER_SWING = 0.25           # share a tier's count may change by
MAX_RESIDENTIAL_SWING = 0.20    # share a capacity state's residential locations may change by


class PipelineError(Exception):
    """The run stopped; the message says where and why."""


SECRETS = ("CENSUS_API_KEY", "FCC_API_TOKEN", "FCC_USERNAME")


def redact(text: str, env: dict) -> str:
    """text without the credentials in env or any key= in a URL. Reports, issues and pull request comments
    are public, and GitHub only masks secrets in run logs."""
    for name in SECRETS:
        if env.get(name):
            text = text.replace(env[name], "***")
    return re.sub(r"([?&](?:key|token|hash_value)=)[^&\s'\"]+", r"\1***", text)


# ---------------------------------------------------------------- releases

@dataclasses.dataclass
class Release:
    fcc_as_of: str
    acs_vintage: int
    ookla_year: int
    ookla_quarter: int
    mode: str                  # latest | config | backfill
    capacity: bool

    @property
    def key(self) -> str:
        return f"release={self.fcc_as_of}"

    def overlay(self) -> dict:
        return {"fcc": {"as_of": self.fcc_as_of}, "acs": {"vintage": self.acs_vintage},
                "ookla": {"year": self.ookla_year, "quarter": self.ookla_quarter}}

    def sources(self) -> dict:
        return {"fcc_as_of": self.fcc_as_of, "acs_vintage": f"{self.acs_vintage - 4}-{self.acs_vintage} 5-year",
                "ookla_quarter": f"{self.ookla_year} Q{self.ookla_quarter}"}


def paired_sources(as_of: dt.date) -> tuple[int, int, int]:
    """(ACS vintage, Ookla year, Ookla quarter) that were out on an FCC as-of date, for a backfill.

    ACS 5-year vintage Y comes out in December of Y+1, so on June 30 of year T the newest is T-2 and on
    December 31 it is T-1. Ookla: the quarter the date falls in."""
    if (as_of.month, as_of.day) not in ((6, 30), (12, 31)):
        raise PipelineError(f"{as_of} isn't an FCC as-of date (they are June 30 and December 31).")
    acs = as_of.year - 2 if as_of.month == 6 else as_of.year - 1
    return acs, as_of.year, (as_of.month - 1) // 3 + 1


def resolve_release(arg: str, cfg: dict, latest: dict | None = None) -> Release:
    """'config', 'latest' (latest = {'fcc': date, 'acs': int, 'ookla': (y, q)}, from newest_releases) or a date."""
    if arg == "config":
        return Release(str(cfg["fcc"]["as_of"]), int(cfg["acs"]["vintage"]), int(cfg["ookla"]["year"]),
                       int(cfg["ookla"]["quarter"]), "config", True)
    if arg == "latest":
        if not latest:
            raise PipelineError("latest needs the newest releases (FCC credentials for the FCC's).")
        return Release(str(latest["fcc"]), int(latest["acs"]), int(latest["ookla"][0]), int(latest["ookla"][1]),
                       "latest", True)
    try:
        as_of = dt.date.fromisoformat(arg)
    except ValueError:
        raise PipelineError(f"--release takes latest, config or an FCC as-of date (YYYY-MM-DD), not {arg!r}.")
    if str(as_of) == str(cfg["fcc"]["as_of"]):
        return dataclasses.replace(resolve_release("config", cfg), mode="backfill", capacity=False)
    acs, y, q = paired_sources(as_of)
    return Release(str(as_of), acs, y, q, "backfill", False)


def newest_releases(cfg: dict, env: dict) -> dict:
    """The newest FCC as-of date, ACS vintage and Ookla quarter, from the same checks as the monthly data check."""
    import httpx

    from smm import freshness
    from smm.fetch_raw import PAUSE_SECONDS, USER_AGENT
    from smm.fetch_summaries import latest_as_of

    with httpx.Client(timeout=60, follow_redirects=True) as client:
        headers = {"username": env.get("FCC_USERNAME", ""), "hash_value": env.get("FCC_API_TOKEN", ""),
                   "User-Agent": USER_AGENT}
        fcc = latest_as_of(client, headers, PAUSE_SECONDS)
        acs = freshness.check_acs(client, f"{int(cfg['acs']['vintage']) - 4}-{cfg['acs']['vintage']} 5-year")
        ookla = freshness.check_ookla(client, f"{cfg['ookla']['year']} Q{cfg['ookla']['quarter']}")
    for s in (acs, ookla):
        if s["state"] == freshness.ERROR:
            raise PipelineError(s["note"])
    return {"fcc": fcc, "acs": freshness.parse_acs_vintage(acs["latest"]),
            "ookla": freshness.parse_quarter(ookla["latest"])}


# ---------------------------------------------------------------- hashing and manifests

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def table_hash(con: duckdb.DuckDBPyConnection, path: Path) -> str:
    """A hash of a parquet file's rows in a fixed order, so the same data hashes the same whatever wrote it."""
    p = str(path).replace("'", "''")
    return con.execute(f"SELECT md5(coalesce(string_agg(CAST(t AS VARCHAR), chr(10) ORDER BY CAST(t AS VARCHAR)), '')) "
                       f"FROM read_parquet('{p}') AS t").fetchone()[0]


def code_version(root: Path = ROOT) -> str:
    """Git tree hashes of the code, SQL and settings: what a build depends on besides its inputs."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD:src", "HEAD:sql", "HEAD:config"],
                             capture_output=True, text=True, check=True).stdout.split()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "src", "sql", "config"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return hashlib.sha256(("".join(out) + ("+dirty:" + dirty if dirty else "")).encode()).hexdigest()[:16]
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def git_sha(root: Path = ROOT) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def input_key(inputs: list[dict], effective_cfg: dict, code: str) -> str:
    blob = json.dumps({"inputs": sorted((i["name"], i["sha256"]) for i in inputs), "config": effective_cfg,
                       "code": code, "pipeline": PIPELINE_VERSION}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def previous_manifest(builds: Path | None, release: str) -> dict | None:
    """The published manifest of the same release, else of the newest earlier one."""
    if not builds or not (builds / "releases").is_dir():
        return None
    found = sorted(p for p in (builds / "releases").glob("release=*/manifest.json"))
    same = [p for p in found if p.parent.name == f"release={release}"]
    earlier = [p for p in found if p.parent.name.split("=", 1)[1] < release]
    pick = same or earlier[-1:]
    return json.loads(pick[-1].read_text()) if pick else None


# ---------------------------------------------------------------- steps

class Runner:
    """Runs steps as subprocesses with the release's environment, recording each one's time and outcome."""

    def __init__(self, env: dict, log: list[dict], dry: bool = False):
        self.env, self.log, self.dry = env, log, dry

    def module(self, name: str, *args: str, required: bool = True) -> bool:
        return self.command(name, [sys.executable, "-m", f"smm.{name}", *args], required)

    def command(self, label: str, argv: list[str], required: bool = True) -> bool:
        start = time.monotonic()
        print(f"\n==> {label} {' '.join(argv[3:])}".rstrip(), flush=True)
        if self.dry:
            self.log.append({"step": label, "status": "skipped (dry run)", "seconds": 0})
            return True
        tail: list[str] = []
        proc = subprocess.Popen(argv, cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        assert proc.stdout
        for line in proc.stdout:
            print(line, end="", flush=True)
            tail = (tail + [redact(line.rstrip(), self.env)])[-25:]
        code = proc.wait()
        seconds = round(time.monotonic() - start, 1)
        ok = code == 0
        self.log.append({"step": label, "status": "ok" if ok else f"failed (exit {code})", "seconds": seconds,
                         "free_gb": free_gb(), **({} if ok else {"tail": tail})})
        if not ok and required:
            raise PipelineError(f"Step {label} failed (exit {code}). Last lines:\n" + "\n".join(tail))
        return ok

    def call(self, label: str, fn, *args, **kw):
        start = time.monotonic()
        print(f"\n==> {label}", flush=True)
        try:
            result = None if self.dry else fn(*args, **kw)
        except (Exception, SystemExit):
            self.log.append({"step": label, "status": "failed", "seconds": round(time.monotonic() - start, 1)})
            raise
        self.log.append({"step": label, "status": "skipped (dry run)" if self.dry else "ok",
                         "seconds": round(time.monotonic() - start, 1), "free_gb": free_gb()})
        return result


def free_gb(path: Path = ROOT) -> float:
    """Free disk where the build runs, in GB, to show how close a run came to filling the runner."""
    return round(shutil.disk_usage(path).free / 1e9, 1)


def celestrak_latest(dest: Path = CELESTRAK_DIR, root: Path = ROOT) -> str:
    """Copy the newest shell counts from the celestrak-snapshots branch (what `make celestrak-latest` does)."""
    dest.mkdir(parents=True, exist_ok=True)
    fetch = subprocess.run(["git", "-C", str(root), "fetch", "--depth=1", "origin", "celestrak-snapshots"],
                           capture_output=True, text=True)
    if fetch.returncode:
        raise PipelineError(f"Couldn't fetch the celestrak-snapshots branch: {fetch.stderr.strip()[-300:]}")
    for name in ("starlink_shells_latest.csv", "starlink_daily.csv"):
        out = subprocess.run(["git", "-C", str(root), "show", f"FETCH_HEAD:{name}"], capture_output=True, text=True)
        if out.returncode:
            raise PipelineError(f"celestrak-snapshots has no {name}.")
        (dest / name).write_text(out.stdout)
    last = (dest / "starlink_daily.csv").read_text().strip().splitlines()[-1]
    return last.split(",", 1)[0]


def collect_inputs(raw_fcc: Path, cfg: dict, capacity: bool = False) -> list[dict]:
    """Every raw file the build reads, with its size and hash (ZIPs as downloaded; they are unzipped later)."""
    files = [p for p in sorted(raw_fcc.rglob("*")) if p.is_file() and p.suffix in (".csv", ".zip", ".parquet")
             and not (p.suffix == ".csv" and "locations" in p.relative_to(raw_fcc).parts)]
    o = cfg["ookla"]
    ookla = ROOT / "data" / "raw" / "ookla" / f"fixed_{o['year']}q{o['quarter']}.parquet"
    bead = ROOT / "data" / "raw" / "bead"
    files += [ookla] if ookla.exists() else []
    files += sorted(bead.glob("*.parquet")) if bead.is_dir() else []
    shells = ROOT / cfg["capacity"]["latitude"]["shells_file"]
    files += [shells] if capacity and shells.exists() else []
    out = []
    for p in files:
        name = str(p.relative_to(raw_fcc.parent.parent)) if p.is_relative_to(raw_fcc.parent.parent) else \
            str(p.relative_to(ROOT))
        out.append({"name": name, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    return out


def unzip_locations(raw_fcc: Path, states: list[str], lean: bool) -> None:
    from smm.locations import state_files

    for st in states:
        state_files(st, raw_fcc / "locations")
        if lean:      # the CSVs are all the build needs; the ZIPs only take disk space on a runner
            for z in (raw_fcc / "locations" / st).glob("*.zip"):
                z.unlink()


def fetch_ookla(cfg: dict) -> Path:
    from smm.download import fetch_once
    from smm.ingest_ookla import url_for
    from smm.paths import RAW_OOKLA

    o = cfg["ookla"]
    return fetch_once(url_for(int(o["year"]), int(o["quarter"])), RAW_OOKLA / f"fixed_{o['year']}q{o['quarter']}.parquet")


# ---------------------------------------------------------------- checks after the build

def tier_counts(con: duckdb.DuckDBPyConnection, path: Path, column: str = "tier") -> dict:
    p = str(path).replace("'", "''")
    return dict(con.execute(f"SELECT {column}, count(*) FROM read_parquet('{p}') GROUP BY 1").fetchall())


def quality_checks(stats: dict, previous: dict | None) -> list[dict]:
    """Findings about the outputs, alone and against the previous build."""
    out = []
    counties = stats.get("counties", 0)
    if not 3000 <= counties <= 3300:
        out.append({"source": "outputs", "level": contracts.ERROR, "kind": "row_count",
                    "message": f"{counties:,} counties scored; the US has about 3,220 (with Puerto Rico's)."})
    prev = (previous or {}).get("stats") or {}
    if prev.get("counties") and abs(counties - prev["counties"]) > MAX_COUNTY_CHANGE:
        out.append({"source": "outputs", "level": contracts.WARNING, "kind": "row_count",
                    "message": f"{counties:,} counties, {prev['counties']:,} in the previous build."})
    for tier, n in (stats.get("tiers") or {}).items():
        before = (prev.get("tiers") or {}).get(tier)
        if before and before >= 20 and abs(n - before) / before > MAX_TIER_SWING:
            out.append({"source": "outputs", "level": contracts.WARNING, "kind": "tier_swing",
                        "message": f"{tier}: {n:,} counties, {before:,} in the previous build "
                                   f"({(n - before) / before:+.0%})."})
    if stats.get("bead_share_over_1"):
        out.append({"source": "outputs", "level": contracts.ERROR, "kind": "bead_share",
                    "message": f"{stats['bead_share_over_1']:,} counties have terrestrial BEAD awards for more than "
                               f"100% of their unserved homes: awards at served homes were counted."})
    for st, n in (stats.get("residential_locations") or {}).items():
        before = (prev.get("residential_locations") or {}).get(st)
        if before and abs(n - before) / before > MAX_RESIDENTIAL_SWING:
            out.append({"source": "outputs", "level": contracts.WARNING, "kind": "row_count",
                        "message": f"{st}: {n:,} residential locations, {before:,} in the previous build."})
    return out


def read_site_tiers(path: Path = SITE_SCORE_CSV) -> dict[str, tuple[str, str]]:
    if not path.exists():
        return {}
    with open(path, newline="") as fh:
        return {r["county_fips"]: (r.get("county_name", ""), r["tier"]) for r in csv.DictReader(fh)}


def tier_movers(before: dict[str, tuple[str, str]], after: dict[str, tuple[str, str]]) -> dict:
    moves = Counter()
    examples: dict[str, list[str]] = {}
    for fips, (name, tier) in after.items():
        old = before.get(fips, ("", "new county"))[1]
        if old != tier:
            moves[(old, tier)] += 1
            examples.setdefault(f"{old} -> {tier}", []).append(name or fips)
    gone = sorted(set(before) - set(after))
    return {"changed": sum(moves.values()), "moves": {f"{a} -> {b}": n for (a, b), n in moves.most_common()},
            "examples": {k: v[:5] for k, v in examples.items()}, "dropped": gone[:20]}


# ---------------------------------------------------------------- config/weights.yaml for a new release

def apply_release_to_weights(text: str, rel: Release) -> str:
    """config/weights.yaml with the release's fcc.as_of, acs.vintage and ookla year/quarter, comments kept."""
    wanted = {("fcc", "as_of"): f'"{rel.fcc_as_of}"', ("acs", "vintage"): str(rel.acs_vintage),
              ("ookla", "year"): str(rel.ookla_year), ("ookla", "quarter"): str(rel.ookla_quarter)}
    done, section, lines = set(), None, []
    for line in text.splitlines(keepends=True):
        top = re.match(r"^([A-Za-z_]\w*):", line)
        if top:
            section = top.group(1)
        m = re.match(r"^(\s+)(\w+):(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", line)
        if m and not top and (section, m.group(2)) in wanted and (section, m.group(2)) not in done:
            key = (section, m.group(2))
            new = wanted[key]
            comment = m.group(5) or ""
            if comment:   # keep the comment where it was when the new value is no longer than the old one
                pad = max(1, len(m.group(4)) + len(comment) - len(comment.lstrip()) - len(new))
                comment = " " * pad + comment.lstrip()
            line = f"{m.group(1)}{m.group(2)}:{m.group(3) or ' '}{new}{comment}{m.group(6)}"
            done.add(key)
        lines.append(line)
    missing = set(wanted) - done
    if missing:
        raise PipelineError(f"Couldn't find {sorted('.'.join(k) for k in missing)} in config/weights.yaml")
    return "".join(lines)


# ---------------------------------------------------------------- report

def shown_tiers(stats: dict) -> dict:
    """Tier counts as the site shows them. stats["tiers"] is the v1 score, which every release has and the
    swing checks compare; counties the capacity model holds move from their v1 tier to Hold."""
    held = stats.get("hold_from") or {}
    out = {t: n - held.get(t, 0) for t, n in (stats.get("tiers") or {}).items()}
    if held:
        out["Hold"] = sum(held.values())
    return out


def report_markdown(m: dict) -> str:
    rel, src = m["release"], m["sources"]
    lines = [f"## Rebuild of FCC release {rel} ({m['mode']}): **{m['status']}**", "",
             f"Sources: FCC as of {src['fcc_as_of']}, ACS {src['acs_vintage']}, Ookla {src['ookla_quarter']}"
             + (f", CelesTrak snapshot {src['celestrak_snapshot']}" if src.get("celestrak_snapshot") else "")
             + (". Capacity model: " + ", ".join(m.get("capacity_states", [])) if m.get("capacity_states")
                else ". No capacity model in this build."), ""]
    stats = m.get("stats") or {}
    if stats.get("tiers"):
        lines.append("Tiers: " + ", ".join(f"{t} {n:,}" for t, n in sorted(shown_tiers(stats).items(), key=lambda x: -x[1]))
                     + f" ({stats.get('counties', 0):,} counties)")
        lines.append("")
    if "window_closing" in stats:
        line = f"Window closing: {stats['window_closing']:,} counties."
        at_served = stats.get("bead_terrestrial_at_served") or {}
        if at_served:
            line += (" Terrestrial BEAD award homes the FCC map already lists with terrestrial 100/20 (left out): "
                     + ", ".join(f"{st} {a:,} of {n:,}" for st, (a, n) in sorted(at_served.items())) + ".")
        lines += [line, ""]
    mv = m.get("movers")
    if mv is not None:
        if mv["changed"]:
            lines.append(f"**{mv['changed']} counties changed tier** against the committed site data:")
            for k, n in list(mv["moves"].items())[:8]:
                lines.append(f"- {k}: {n} (e.g. {', '.join(mv['examples'].get(k, [])[:3])})")
        else:
            lines.append("No county changed tier against the committed site data.")
        lines.append("")
    if m.get("error"):
        lines += ["### Why it stopped", "", "```", m["error"][:4000], "```", ""]
    findings = m.get("findings", [])
    if findings:
        lines += ["### Contracts, schema drift and quality", "", contracts.summarize(findings), ""]
    elif m.get("fingerprints"):
        lines += ["Every source matched its contract; no schema drift or output swings.", ""]
    else:
        lines += ["The run stopped before the sources were checked against their contracts.", ""]
    checks = m.get("checks") or {}
    if checks:
        lines += ["### Tests and eval", ""] + [f"- {k}: {v}" for k, v in checks.items()] + [""]
    lines += ["### Steps", "", "| Step | Result | Seconds | Free disk (GB) |", "| --- | --- | ---: | ---: |"]
    lines += [f"| {s['step']} | {s['status']} | {s['seconds']:g} | {s.get('free_gb', '')} |" for s in m.get("steps", [])]
    free = [s["free_gb"] for s in m.get("steps", []) if s.get("free_gb") is not None]
    disk = f"Free disk at the start: {m.get('free_gb_start', '?')} GB"
    disk += f"; least during the run: {min(free):g} GB." if free else "."
    raw = sum(fp.get("bytes", 0) for fp in (m.get("fingerprints") or {}).values())
    if raw:
        disk += f" Raw files checked against the contracts (unzipped): {raw / 1e9:,.1f} GB."
    lines += ["", disk]
    lines += ["", "### Inputs", "", "| File | MB | sha256 |", "| --- | ---: | --- |"]
    lines += [f"| {i['name']} | {i['bytes'] / 1e6:,.1f} | `{i['sha256'][:12]}` |" for i in m.get("inputs", [])]
    if m.get("outputs"):
        lines += ["", "### Published outputs", "", "| File | Rows | Content hash |", "| --- | ---: | --- |"]
        lines += [f"| {o['name']} | {o.get('rows', '')} | `{o.get('content_hash', '')[:12]}` |" for o in m["outputs"]]
    lines += ["", f"Input key `{m.get('input_key', '')[:16]}`, code `{m.get('code_version', '')}`, "
                  f"commit `{m.get('git_sha', '')[:10]}`, built {m.get('built_at', '')}."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- one release

def run_release(rel: Release, env: dict, builds: Path | None = None, work_root: Path = BUILD_DIR,
                force: bool = False, lean: bool = False, checks: bool = False, dry: bool = False) -> dict:
    """Build one release. Returns its manifest; raises PipelineError (after writing the alert) on failure."""
    work = work_root / rel.key
    raw_fcc, processed, out = work / "raw" / "fcc", work / "processed", work / "out"
    for d in (raw_fcc, processed):
        d.mkdir(parents=True, exist_ok=True)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    overlay = work / "overlay.yaml"
    overlay.write_text(yaml.safe_dump(rel.overlay(), sort_keys=False))
    base_cfg = yaml.safe_load(CONFIG.read_text())
    cfg = deep_merge(base_cfg, rel.overlay())
    states = [s.upper() for s in cfg["capacity"]["states"]] if rel.capacity else []
    step_env = {**env, "SMM_RAW_FCC": str(raw_fcc), "SMM_PROCESSED": str(processed),
                "SMM_CONFIG_OVERLAY": str(overlay), "PYTHONUNBUFFERED": "1"}
    steps: list[dict] = []
    run = Runner(step_env, steps, dry=dry)
    previous = previous_manifest(builds, rel.fcc_as_of)
    manifest = {"release": rel.fcc_as_of, "partition": rel.key, "mode": rel.mode, "status": "running",
                "pipeline_version": PIPELINE_VERSION, "sources": rel.sources(), "capacity_states": states,
                "git_sha": git_sha(), "code_version": code_version(),
                "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "previous_build": (previous or {}).get("built_at"), "free_gb_start": free_gb(), "steps": steps,
                "findings": []}
    try:
        if not (env.get("FCC_USERNAME") and env.get("FCC_API_TOKEN")):
            raise PipelineError("Set FCC_USERNAME and FCC_API_TOKEN (in .env locally, as repository secrets in CI).")
        if not env.get("CENSUS_API_KEY") and not dry:   # the Census API refuses calls without a key
            raise PipelineError("Set CENSUS_API_KEY (in .env locally; as a repository secret for the rebuild "
                                "workflow: Settings > Secrets and variables > Actions). The Census API answers "
                                "nothing without one.")
        if not rel.capacity and previous and previous.get("release") == rel.fcc_as_of \
                and previous.get("capacity_states"):
            raise PipelineError(f"Release {rel.fcc_as_of} is already published with the capacity model, and a "
                                "backfill would replace it with the county layer only. Leave it out of the backfill.")
        if dry:   # a plan: list what the FCC has for this release, download and build nothing
            lister = Runner(step_env, steps)
            lister.module("fetch_summaries", "--list")
            if states:
                lister.module("fetch_raw", "fcc", "--list")
            manifest["status"] = "planned"
            return finish(manifest, out, publish=False)
        # 1. downloads
        run.module("fetch_summaries")
        if states:
            run.module("fetch_raw", "fcc")
            run.module("fetch_raw", "bead")
        run.call("fetch Ookla tiles", fetch_ookla, cfg)
        if states:
            manifest["sources"]["celestrak_snapshot"] = run.call("celestrak-latest", celestrak_latest)
            manifest["sources"]["bead_version"] = cfg["bead"]["download"]["version"]

        # 2. what came in, and whether it's already built
        manifest["inputs"] = run.call("hash inputs", collect_inputs, raw_fcc, cfg, bool(states)) or []
        manifest["input_key"] = input_key(manifest["inputs"], cfg, manifest["code_version"])
        # a latest build main doesn't name yet is built again, so its pull request is proposed again
        unmerged = rel.mode == "latest" and deep_merge(base_cfg, rel.overlay()) != base_cfg
        if previous and previous.get("release") == rel.fcc_as_of and previous.get("input_key") == \
                manifest["input_key"] and previous.get("status") == "built" and not (force or unmerged):
            manifest["status"] = "unchanged"
            print(f"\nRelease {rel.fcc_as_of}: inputs, settings and code match the published build "
                  f"({previous.get('built_at')}); nothing to do. --force rebuilds it.")
            return finish(manifest, out)
        if states:
            run.call("unzip location files", unzip_locations, raw_fcc, states, lean)

        # 3. contracts and schema drift
        found = run.call("check contracts and schema drift", contracts.check_all, cfg, raw_fcc=raw_fcc,
                         previous=(previous or {}).get("fingerprints"), include_capacity=bool(states))
        if found:
            manifest["findings"] += found[0]
            manifest["fingerprints"] = found[1]
            print(contracts.summarize(found[0]))
        if any(f["level"] == contracts.ERROR for f in manifest["findings"]):
            raise PipelineError("A source broke its contract:\n" + contracts.summarize(
                [f for f in manifest["findings"] if f["level"] == contracts.ERROR]))

        # 4. the build: the same modules `make rebuild` runs
        run.module("ingest_acs")
        run.module("ingest_acs", "--pre-starlink")
        run.module("build_county_base")
        run.module("ingest_ookla")
        run.module("ookla_county")
        run.module("competitors")
        run.module("score_v1")
        run.module("sanity_v1")
        if states:
            run.module("locations")
            if lean:   # the location CSVs are the biggest files on the runner; the parquet has what's needed
                for st in states:
                    for f in (raw_fcc / "locations" / st).glob("*.csv"):
                        f.unlink()
            run.module("bead")
            run.module("capacity")
            run.module("capacity_check")
        baseline = read_site_tiers()
        if rel.mode in ("latest", "config"):
            run.module("export_site")
            run.module("history")
            run.module("sensitivity", "--write")
            run.module("tier_map")
            manifest["movers"] = tier_movers(baseline, read_site_tiers())
        if rel.mode == "latest":
            run.module("freshness", "--write", required=False)
            CONFIG.write_text(apply_release_to_weights(CONFIG.read_text(), rel))
        if checks:
            c = {}
            c["unit tests"] = "passed" if run.command("pytest", [sys.executable, "-m", "pytest", "-q"],
                                                      required=False) else "FAILED (see the run log)"
            c["MCP eval"] = "passed" if run.module("mcp_eval", required=False) else \
                "FAILED: some expected answers moved with the new data (see the run log)"
            manifest["checks"] = c

        # 5. outputs and their checks
        if not dry:
            manifest["outputs"], manifest["stats"] = publishable(processed, out, states)
            q = quality_checks(manifest["stats"], previous)
            manifest["findings"] += q
            if any(f["level"] == contracts.ERROR for f in q):
                raise PipelineError("The outputs failed a check:\n" + contracts.summarize(q))
        manifest["status"] = "built"
        return finish(manifest, out)
    except (Exception, SystemExit) as e:   # anything that stops the run gets the same report and alert
        if not isinstance(e, PipelineError):
            import traceback
            where = steps[-1]["step"] if steps else "setup"
            detail = "".join(traceback.format_exception(e)[-6:]) if not isinstance(e, SystemExit) else str(e)
            e = PipelineError(f"Stopped after step {where} with {type(e).__name__}:\n{detail}")
        manifest["status"] = "failed"
        manifest["error"] = redact(str(e), env)
        finish(manifest, out, publish=False)
        write_alert(manifest, work_root)
        raise PipelineError(manifest["error"]) from None


def publishable(processed: Path, out: Path, states: list[str]) -> tuple[list[dict], dict]:
    """Copy the allowlisted outputs into the partition and describe them."""
    con = duckdb.connect()
    outputs = []
    for src_name, dest_name in PUBLISH.items():
        src = processed / src_name
        if not src.exists():
            continue
        dest = out / dest_name
        shutil.copyfile(src, dest)
        o = {"name": dest_name, "bytes": dest.stat().st_size}
        if dest.suffix == ".parquet":
            p = str(dest).replace("'", "''")
            cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{p}')").fetchall()}
            leak = cols & FORBIDDEN_COLUMNS
            if leak:
                dest.unlink()
                raise PipelineError(f"{src_name} has columns {sorted(leak)}, which must never be published.")
            o["rows"] = con.execute(f"SELECT count(*) FROM read_parquet('{p}')").fetchone()[0]
            o["columns"] = len(cols)
            o["content_hash"] = table_hash(con, dest)
        outputs.append(o)
    score = out / "county_score.parquet"
    stats: dict = {}
    if score.exists():
        stats["tiers"] = tier_counts(con, score)
        stats["counties"] = sum(stats["tiers"].values())
    cap = out / "county_capacity.parquet"
    if cap.exists():
        p = str(cap).replace("'", "''")
        cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{p}')").fetchall()}
        if "tier" in cols:
            held = dict(con.execute(f"SELECT tier_v1, count(*) FROM read_parquet('{p}') WHERE tier = 'Hold' "
                                    "GROUP BY 1").fetchall())
            stats["hold"], stats["hold_from"] = sum(held.values()), held
        if "bead_terrestrial_share" in cols:
            closing, over = con.execute(
                f"SELECT count(*) FILTER (WHERE window_closing), count(*) FILTER (WHERE bead_terrestrial_share > 1) "
                f"FROM read_parquet('{p}')").fetchone()
            stats["window_closing"], stats["bead_share_over_1"] = closing, over
    meta_file = out / "capacity_meta.json"
    if meta_file.exists():
        bead = json.loads(meta_file.read_text()).get("bead") or {}
        at_served = {st: [b["terrestrial_at_served"], b["terrestrial_matched"]] for st, b in bead.items()
                     if "terrestrial_at_served" in b}
        if at_served:
            stats["bead_terrestrial_at_served"] = at_served
    res: dict = {}
    for st in states:
        loc = processed / f"locations_{st.lower()}.parquet"
        if loc.exists():
            p = str(loc).replace("'", "''")
            res[st] = con.execute(f"SELECT count(*) FROM read_parquet('{p}') WHERE residential").fetchone()[0]
    if res:
        stats["residential_locations"] = res
    return outputs, stats


def finish(manifest: dict, out: Path, publish: bool = True) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
    (out / "report.md").write_text(report_markdown(manifest))
    if not publish:
        (out / "FAILED").write_text(manifest.get("error", manifest["status"]) + "\n")
    return manifest


def write_alert(manifest: dict, work_root: Path = BUILD_DIR) -> Path:
    work_root.mkdir(parents=True, exist_ok=True)
    path = work_root / "alert.md"
    path.write_text(f"The automated rebuild of FCC release {manifest['release']} stopped.\n\n"
                    f"```\n{manifest.get('error', '')[:3000]}\n```\n\n" + report_markdown(manifest))
    return path


# ---------------------------------------------------------------- staleness

def stale_sources(report: dict, today: dt.date, celestrak_daily: Path | None = None) -> list[str]:
    """Sources that have stopped publishing, from docs/freshness.json (the monthly check) and the CelesTrak
    snapshots. Different from "a newer release is out": these are releases that should exist and don't."""
    from smm import freshness

    out = []
    for s in report.get("sources", []):
        if s.get("state") == freshness.ERROR:
            out.append(f"{s.get('name', s.get('source'))}: the monthly check couldn't reach it ({s.get('note', '')}).")
            continue
        latest = s.get("latest")
        if not latest:
            continue
        if s["source"] == "fcc":
            d = dt.date.fromisoformat(latest)
            if (today - d).days > 425:   # releases come about 6 months after each as-of date, twice a year
                out.append(f"FCC: the newest release is as of {d}, over 14 months ago; the next one is overdue.")
        elif s["source"] == "acs":
            v = freshness.parse_acs_vintage(latest)
            if today > dt.date(v + 3, 3, 1):   # vintage v+1 comes out in December of v+2, give or take a month
                out.append(f"ACS: the newest 5-year release is {latest}; the {v + 1} one is overdue.")
        elif s["source"] == "ookla":
            y, q = freshness.parse_quarter(latest)
            quarter_end = dt.date(y, 3 * q, 30 if q in (2, 3) else 31)
            if (today - quarter_end).days > 183:
                out.append(f"Ookla: the newest fixed tiles are {latest}, over six months old.")
    if celestrak_daily and celestrak_daily.exists():
        rows = celestrak_daily.read_text().strip().splitlines()
        if len(rows) > 1:
            last = dt.date.fromisoformat(rows[-1].split(",", 1)[0][:10])
            if (today - last).days > 3:
                out.append(f"CelesTrak: the newest daily snapshot is from {last}; the daily workflow may be failing.")
    return out


# ---------------------------------------------------------------- the published branch

def write_index(builds: Path) -> Path:
    """builds/index.csv: one row per published release, newest first."""
    rows = []
    for p in sorted((builds / "releases").glob("release=*/manifest.json"), reverse=True):
        m = json.loads(p.read_text())
        t = shown_tiers(m.get("stats") or {})
        rows.append({"release": m["release"], "mode": m.get("mode"), "status": m.get("status"),
                     "built_at": m.get("built_at"), "acs_vintage": m["sources"].get("acs_vintage"),
                     "ookla_quarter": m["sources"].get("ookla_quarter"),
                     "celestrak_snapshot": m["sources"].get("celestrak_snapshot", ""),
                     "counties": (m.get("stats") or {}).get("counties", ""), "push": t.get("Push", ""),
                     "grow": t.get("Grow", ""), "low_priority": t.get("Low priority", ""),
                     "hold": (m.get("stats") or {}).get("hold", ""),
                     "warnings": sum(1 for f in m.get("findings", []) if f["level"] == contracts.WARNING),
                     "input_key": m.get("input_key", "")[:16], "git_sha": m.get("git_sha", "")[:10]})
    path = builds / "index.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["release"])
        w.writeheader()
        w.writerows(rows)
    return path


def place_partition(out: Path, builds: Path) -> Path:
    """Replace releases/<partition>/ on the data-builds checkout with a finished build's out/ folder."""
    m = json.loads((out / "manifest.json").read_text())
    if m.get("status") != "built" or (out / "FAILED").exists():
        raise PipelineError(f"{out} isn't a finished build (status {m.get('status')}).")
    dest = builds / "releases" / m["partition"]
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(out, dest)
    return dest


# ---------------------------------------------------------------- which releases a workflow run builds

def decide(event: str, release_input: str = "", backfill_input: str = "", freshness_json: Path | None = None) -> list[dict]:
    """[{release, mode}] for the rebuild workflow's matrix."""
    if event == "pull_request":
        return [{"release": "config", "mode": "config"}]
    if event == "workflow_run":
        status = json.loads(freshness_json.read_text()).get("status") if freshness_json and freshness_json.exists() else ""
        return [{"release": "latest", "mode": "latest"}] if status == "update_available" else []
    jobs = []
    rel = (release_input or "latest").strip()
    if rel and rel != "none":
        jobs.append({"release": rel, "mode": rel if rel in ("latest", "config") else "backfill"})
    for d in filter(None, (x.strip() for x in (backfill_input or "").replace(" ", ",").split(","))):
        paired_sources(dt.date.fromisoformat(d))   # fail early on a date that isn't an FCC release
        if not any(j["release"] == d for j in jobs):
            jobs.append({"release": d, "mode": "backfill"})
    return jobs


# ---------------------------------------------------------------- CLI

def _gh_output(**kw) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as fh:
            for k, v in kw.items():
                fh.write(f"{k}={v}\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The automated rebuild, one FCC release at a time.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "plan"):
        p = sub.add_parser(name)
        p.add_argument("--release", default="config", help="latest, config or an FCC as-of date (YYYY-MM-DD)")
        p.add_argument("--builds", type=Path, help="a data-builds checkout, for the previous build's manifest")
        p.add_argument("--force", action="store_true", help="build even when the inputs match the published build")
        p.add_argument("--lean", action="store_true", help="delete raw files once used (for small CI disks)")
        p.add_argument("--checks", action="store_true", help="also run the unit tests and the MCP eval")
    st = sub.add_parser("staleness")
    st.add_argument("--freshness", type=Path, default=ROOT / "docs" / "freshness.json")
    st.add_argument("--celestrak-daily", type=Path)
    st.add_argument("--out", type=Path, help="write the alert text here when something is stale")
    d = sub.add_parser("decide")
    d.add_argument("--event", required=True)
    d.add_argument("--release", default="")
    d.add_argument("--backfill", default="")
    d.add_argument("--freshness", type=Path, default=ROOT / "docs" / "freshness.json")
    pub = sub.add_parser("publish", help="place finished builds on a data-builds checkout and rewrite its index")
    pub.add_argument("--builds", type=Path, required=True)
    pub.add_argument("outs", nargs="+", type=Path)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "decide":
            jobs = decide(args.event, args.release, args.backfill, args.freshness)
            print(json.dumps(jobs))
            _gh_output(matrix=json.dumps({"include": jobs}), count=len(jobs),
                       latest=str(any(j["mode"] == "latest" for j in jobs)).lower())
            return 0
        if args.cmd == "staleness":
            report = json.loads(args.freshness.read_text()) if args.freshness.exists() else {}
            stale = stale_sources(report, dt.datetime.now(dt.timezone.utc).date(), args.celestrak_daily)
            print("\n".join(stale) or "No source looks stale.")
            if stale and args.out:
                args.out.write_text("A source the model depends on looks stale:\n\n" + "\n".join(f"- {s}" for s in stale)
                                    + "\n\nThe rebuild still uses the newest data each source has published.\n")
            _gh_output(stale=str(bool(stale)).lower())
            return 0
        if args.cmd == "publish":
            for out in args.outs:
                print(f"Placed {place_partition(out, args.builds)}")
            print(f"Wrote {write_index(args.builds)}")
            return 0

        cfg = config()
        latest = None
        if args.release == "latest":
            try:
                latest = newest_releases(cfg, os.environ)
            except Exception as e:
                why = redact(f"Couldn't look up the newest releases ({type(e).__name__}): {e}", os.environ)
                BUILD_DIR.mkdir(parents=True, exist_ok=True)
                (BUILD_DIR / "alert.md").write_text(f"The automated rebuild stopped.\n\n```\n{why}\n```\n")
                raise PipelineError(why) from None
        rel = resolve_release(args.release, cfg, latest)
        print(f"Release {rel.fcc_as_of} ({rel.mode}): {rel.sources()}; capacity model "
              f"{'for ' + ', '.join(cfg['capacity']['states']) if rel.capacity else 'skipped'}")
        _gh_output(release=rel.fcc_as_of, mode=rel.mode, partition=rel.key)
        m = run_release(rel, dict(os.environ), builds=args.builds, force=args.force, lean=args.lean,
                        checks=args.checks, dry=args.cmd == "plan")
        print("\n" + report_markdown(m))
        _gh_output(status=m["status"], report=str(BUILD_DIR / rel.key / "out" / "report.md"),
                   changed=(m.get("movers") or {}).get("changed", 0))
        return 0
    except PipelineError as e:
        print(f"\nStopped: {e}", file=sys.stderr)
        if os.environ.get("GITHUB_ACTIONS"):   # an annotation, so the reason shows on the run's page and checks
            text = str(e)[:2000].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
            print(f"::error title=Rebuild stopped::{text}")
        _gh_output(status="failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
