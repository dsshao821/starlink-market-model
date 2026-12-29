"""Download the three nationwide FCC files the county score reads, through the FCC's public data API.

Until now these were downloaded by hand from the National Broadband Map (data/raw/fcc/README.md). The
public data API lists them with every other file of a release, so the automated rebuild (smm.pipeline)
fetches them the same way smm.fetch_raw fetches the state location files:

| Saved as               | File in the FCC's listing                                        |
| ---------------------- | ---------------------------------------------------------------- |
| geo_summary.csv        | Fixed Broadband Summary by Geography Type                         |
| provider_summary.csv   | Provider Summary by Geography Type                                |
| provider_list.csv      | Provider List                                                     |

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
import zipfile
from pathlib import Path

import httpx

from smm.fetch_raw import (FCC_API, PAUSE_SECONDS, USER_AGENT, FetchError, _check, _field, _get, _json, describe,
                           stream_to)
from smm.paths import RAW_FCC, config

# target name -> (words that must all be in the file name or subcategory, words that must not be)
TARGETS = {
    "geo_summary": (("summary", "geograph"), ("provider", "mobile")),
    "provider_summary": (("provider", "summary", "geograph"), ("mobile",)),
    "provider_list": (("provider", "list"), ("summary",)),
}


def _text(row: dict) -> str:
    return " ".join(_field(row, k).lower().replace("_", " ") for k in ("file_name", "subcategory", "category"))


def pick_summary_files(rows: list[dict]) -> dict[str, dict]:
    """The one listing row for each target. Raises FetchError naming what was found when a target is missing
    or ambiguous, so a renamed FCC file fails loudly instead of being guessed at."""
    nationwide = [r for r in rows if _field(r, "category").lower() != "state"]   # state files are per state
    out, problems = {}, []
    for target, (must, never) in TARGETS.items():
        found = []
        for r in nationwide:
            text = _text(r)
            ftype = _field(r, "file_type").lower()
            if ftype and ftype != "csv":
                continue
            if all(w in text for w in must) and not any(w in text for w in never):
                found.append(r)
        if len(found) > 1:   # prefer the fixed-broadband file when both kinds are listed
            fixed = [r for r in found if "fixed" in _text(r) or "fixed" in _field(r, "technology_type").lower()]
            found = fixed or found
        if not found:
            problems.append(f"no file for {target}")
        elif len(found) > 1:
            problems.append(f"{len(found)} files could be {target}: "
                            + ", ".join(_field(r, "file_name") for r in found[:5]))
        else:
            out[target] = found[0]
    if problems:
        raise FetchError("Couldn't pick the FCC summary files (" + "; ".join(problems) + "). The listing holds "
                         f"(category / subcategory / technology / file type): {describe(rows)}")
    return out


def list_release(client: httpx.Client, headers: dict, as_of: str, pause: float) -> list[dict]:
    """Every file the FCC lists for an availability release, after checking the release exists."""
    r = _get(client, f"{FCC_API}/listAsOfDates", headers, pause)
    _check(r, "the list of release dates")
    dates = {str(d.get("as_of_date", ""))[:10] for d in _json(r, "the list of release dates")
             if str(d.get("data_type", "")).lower() == "availability"}
    if as_of not in dates:
        raise FetchError(f"The FCC lists no availability release as of {as_of} (latest: {sorted(dates)[-4:]}).")
    r = _get(client, f"{FCC_API}/downloads/listAvailabilityData/{as_of}", headers, pause)
    _check(r, f"the file list for {as_of}")
    return _json(r, f"the file list for {as_of}")


def latest_as_of(client: httpx.Client, headers: dict, pause: float) -> str:
    r = _get(client, f"{FCC_API}/listAsOfDates", headers, pause)
    _check(r, "the list of release dates")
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
    for target, row in picked.items():
        dest = root / f"{target}.csv"
        sidecar = root / f"{target}.source.json"
        source = {"as_of": as_of, "file_id": _field(row, "file_id"), "file_name": _field(row, "file_name"),
                  "record_count": _field(row, "record_count")}
        line = f"  {target}.csv  <- {source['file_name']}"
        if list_only:
            print(line)
            report[target] = source
            continue
        if dest.exists() and sidecar.exists() and json.loads(sidecar.read_text()).get("file_id") == source["file_id"]:
            print(line + "  already here")
            report[target] = source
            continue
        if not source["file_id"]:
            raise FetchError(f"The listing gives no file_id for {source['file_name']}.")
        zpath = root / f"{target}.zip"
        n = stream_to(client, f"{FCC_API}/downloads/downloadFile/availability/{source['file_id']}", headers, zpath,
                      pause)
        size = extract_csv(zpath, dest)
        zpath.unlink()
        sidecar.write_text(json.dumps(source, indent=2) + "\n")
        print(line + f"  {n / 1e6:,.0f} MB zipped, {size / 1e6:,.0f} MB")
        report[target] = source
    return report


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
