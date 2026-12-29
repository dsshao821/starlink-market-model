"""Download the three nationwide FCC files the county score reads, through the FCC's public data API.

Until now these were downloaded by hand from the National Broadband Map (data/raw/fcc/README.md). The
public data API lists them with every other file of a release, so the automated rebuild (smm.pipeline)
fetches them the same way smm.fetch_raw fetches the state location files:

| Saved as               | File in the FCC's listing (category / subcategory)                          |
| ---------------------- | --------------------------------------------------------------------------- |
| geo_summary.csv        | Summary / Summary by Geography Type - Other Geographies, fixed broadband    |
| provider_summary.csv   | Summary / Provider Summary by Geography Type                                |
| provider_list.csv      | Provider List; when the FCC lists it per state, every state's, joined       |

    uv run --env-file .env python -m smm.fetch_summaries           # into data/raw/fcc/
    uv run --env-file .env python -m smm.fetch_summaries --list    # show what it would pick

Each CSV gets a sidecar `<name>.source.json` with the FCC's file id and name, so running it again skips
a file that is already there from the same FCC file and replaces one from an older file.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import httpx

from smm.fetch_raw import FCC_API, PAUSE_SECONDS, USER_AGENT, FetchError, _check, _field, _get, _json, stream_to
from smm.paths import RAW_FCC, config

# What each target looks like in the FCC's listing (seen in the 2026-06-30 release): category, words the
# subcategory must contain, words it must not, and whether it must be the fixed broadband file.
TARGETS = {
    "geo_summary": ("summary", ("summary by geography type", "other geographies"), ("provider",), True),
    "provider_summary": ("summary", ("provider summary by geography type",), (), False),
    "provider_list": ("", ("provider list",), (), False),
}


def _nationwide(row: dict) -> bool:
    fips = _field(row, "state_fips")
    return not fips.isdigit() or "_us_" in _field(row, "file_name").lower()


def pick_summary_files(rows: list[dict]) -> dict[str, list[dict]]:
    """The listing rows for each target: one nationwide file, or for the provider list, when the FCC only
    lists it per state, every state's file (they are concatenated). Raises FetchError naming what was found
    when a target is missing or ambiguous, so a renamed FCC file fails loudly instead of being guessed at."""
    out, problems = {}, []
    for target, (category, must, never, fixed) in TARGETS.items():
        found = []
        for r in rows:
            sub = _field(r, "subcategory").lower()
            ftype = _field(r, "file_type").lower()
            if ftype and ftype != "csv":
                continue
            if category and _field(r, "category").lower() != category:
                continue
            if not all(w in sub for w in must) or any(w in sub for w in never):
                continue
            if fixed and "mobile" in (_field(r, "technology_type") + _field(r, "file_name")).lower():
                continue
            found.append(r)
        national = [r for r in found if _nationwide(r)]
        if len(national) == 1 or (national and target != "provider_list"):
            found = national
        if not found:
            problems.append(f"no file for {target}")
        elif len(found) > 1 and target != "provider_list":
            problems.append(f"{len(found)} files could be {target}: "
                            + ", ".join(_field(r, "file_name") for r in found[:5]))
        else:
            out[target] = found
    if problems:
        raise FetchError("Couldn't pick the FCC summary files (" + "; ".join(problems) + "). Summary and list "
                         f"files in the listing: {describe_names(rows)}")
    return out


def describe_names(rows: list[dict], limit: int = 30) -> str:
    """Category / subcategory / technology / state: file name, for the files that could be summaries or lists."""
    seen = []
    for r in rows:
        sub = _field(r, "subcategory").lower()
        if "summary" in sub or "list" in sub or "supporting" in sub:
            seen.append(f"{_field(r, 'category')} / {_field(r, 'subcategory')} / {_field(r, 'technology_type') or '-'}"
                        f" / {_field(r, 'state_fips') or '-'}: {_field(r, 'file_name')}")
    seen = sorted(set(seen))
    return "; ".join(seen[:limit]) + (f" (and {len(seen) - limit} more)" if len(seen) > limit else "")


REFUSAL_WAIT_SECONDS = 120


def as_of_dates(client: httpx.Client, headers: dict, pause: float, wait: float = REFUSAL_WAIT_SECONDS) -> httpx.Response:
    """The FCC's list of release dates. A token that worked can be refused (HTTP 403) for a while, as on the
    rebuild check of Dec 29, 2026, so a first refusal is tried once more after a wait before it stops the run."""
    r = _get(client, f"{FCC_API}/listAsOfDates", headers, pause)
    if r.status_code in (401, 403):
        print(f"  The FCC refused the credentials (HTTP {r.status_code}); trying once more in {wait:g} s")
        time.sleep(wait)
        r = _get(client, f"{FCC_API}/listAsOfDates", headers, pause)
    _check(r, "the list of release dates")
    return r


def list_release(client: httpx.Client, headers: dict, as_of: str, pause: float) -> list[dict]:
    """Every file the FCC lists for an availability release, after checking the release exists."""
    r = as_of_dates(client, headers, pause, wait=REFUSAL_WAIT_SECONDS if pause else 0)
    dates = {str(d.get("as_of_date", ""))[:10] for d in _json(r, "the list of release dates")
             if str(d.get("data_type", "")).lower() == "availability"}
    if as_of not in dates:
        raise FetchError(f"The FCC lists no availability release as of {as_of} (latest: {sorted(dates)[-4:]}).")
    r = _get(client, f"{FCC_API}/downloads/listAvailabilityData/{as_of}", headers, pause)
    _check(r, f"the file list for {as_of}")
    return _json(r, f"the file list for {as_of}")


def latest_as_of(client: httpx.Client, headers: dict, pause: float) -> str:
    r = as_of_dates(client, headers, pause, wait=REFUSAL_WAIT_SECONDS if pause else 0)
    dates = sorted(str(d.get("as_of_date", ""))[:10] for d in _json(r, "the list of release dates")
                   if str(d.get("data_type", "")).lower() == "availability")
    if not dates:
        raise FetchError("The FCC listed no availability releases.")
    return dates[-1]


def extract_csv(zip_path: Path, dest: Path) -> int:
    """The ZIP's one CSV, saved as dest. Returns its size."""
    with zipfile.ZipFile(zip_path) as zf:
        csvs = [m for m in zf.namelist() if m.lower().endswith(".csv")]
        if len(csvs) != 1:
            raise FetchError(f"{zip_path.name} holds {len(csvs)} CSV files, expected one: {csvs[:5]}")
        part = dest.with_name(dest.name + ".part")
        with zf.open(csvs[0]) as src, open(part, "wb") as out:
            while chunk := src.read(1 << 22):
                out.write(chunk)
    part.rename(dest)
    return dest.stat().st_size


def fetch_summaries(cfg: dict, env: dict, client: httpx.Client, root: Path = RAW_FCC, list_only: bool = False,
                    pause: float = PAUSE_SECONDS) -> dict:
    user, token = env.get("FCC_USERNAME"), env.get("FCC_API_TOKEN")
    if not (user and token):
        raise FetchError("Set FCC_USERNAME and FCC_API_TOKEN (in .env locally, as repository secrets in CI).")
    as_of = str(cfg["fcc"]["as_of"])
    headers = {"username": user, "hash_value": token, "User-Agent": USER_AGENT}
    picked = pick_summary_files(list_release(client, headers, as_of, pause))
    root.mkdir(parents=True, exist_ok=True)
    report = {}
    for target, files in picked.items():
        dest = root / f"{target}.csv"
        sidecar = root / f"{target}.source.json"
        source = {"as_of": as_of, "file_id": ",".join(_field(r, "file_id") for r in files),
                  "file_name": _field(files[0], "file_name") + (f" and {len(files) - 1} more" if len(files) > 1 else ""),
                  "files": len(files)}
        line = f"  {target}.csv  <- {source['file_name']}"
        if list_only:
            print(line)
            report[target] = source
            continue
        if dest.exists() and sidecar.exists() and json.loads(sidecar.read_text()).get("file_id") == source["file_id"]:
            print(line + "  already here")
            report[target] = source
            continue
        parts, zipped = [], 0
        for i, row in enumerate(files):
            fid = _field(row, "file_id")
            if not fid:
                raise FetchError(f"The listing gives no file_id for {_field(row, 'file_name')}.")
            zpath = root / f"{target}.{i}.zip"
            zipped += stream_to(client, f"{FCC_API}/downloads/downloadFile/availability/{fid}", headers, zpath, pause)
            part = root / f"{target}.{i}.csv"
            extract_csv(zpath, part)
            zpath.unlink()
            parts.append(part)
        size = concat_csvs(parts, dest)
        sidecar.write_text(json.dumps(source, indent=2) + "\n")
        print(line + f"  {zipped / 1e6:,.0f} MB zipped, {size / 1e6:,.0f} MB")
        report[target] = source
    return report


def concat_csvs(parts: list[Path], dest: Path) -> int:
    """One CSV from several with the same header (the per-state provider lists), duplicate rows dropped."""
    if len(parts) == 1:
        parts[0].rename(dest)
        return dest.stat().st_size
    headers = {p.open().readline().strip() for p in parts}
    if len(headers) != 1:
        raise FetchError(f"The {dest.stem} files have different headers, so they can't be joined: {sorted(headers)[:3]}")
    seen, tmp = set(), dest.with_name(dest.name + ".part")
    with open(tmp, "w", newline="") as out:
        out.write(headers.pop() + "\n")
        for p in parts:
            with open(p) as fh:
                next(fh)
                for line in fh:
                    if line not in seen:
                        seen.add(line)
                        out.write(line if line.endswith("\n") else line + "\n")
            p.unlink()
    tmp.rename(dest)
    return dest.stat().st_size


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download the FCC's nationwide summary files for fcc.as_of.")
    ap.add_argument("--list", action="store_true", help="show the files it would pick; download nothing")
    args = ap.parse_args(argv)
    cfg = config()
    try:
        with httpx.Client(timeout=httpx.Timeout(60, read=600), follow_redirects=True) as client:
            print(f"FCC summary files as of {cfg['fcc']['as_of']} into {RAW_FCC}:")
            fetch_summaries(cfg, os.environ, client, list_only=args.list)
    except FetchError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    except httpx.HTTPError as e:
        print(f"Stopped: network error ({type(e).__name__}). Finished files are kept; run it again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
