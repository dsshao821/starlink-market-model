"""Weekend 7: download the raw files the capacity model needs, on your own machine.

    make fetch-raw            # both of the below
    make fetch-fcc            # FCC location files, every fixed technology, for each state in capacity.states
    make fetch-bead           # BroadbandExpanded's BEAD LOCATION, PROJECT and SUBGRANTEE files
    uv run --env-file .env python -m smm.fetch_raw fcc --list   # list the FCC files, download nothing

FCC: uses the National Broadband Map's public data API (https://broadbandmap.fcc.gov/api/public/map),
the same one the monthly data check uses. It needs your FCC account's username and API token, read from
FCC_USERNAME and FCC_API_TOKEN (put them in .env; see .env.example). Three calls:

- listAsOfDates                                   is fcc.as_of an availability release?
- downloads/listAvailabilityData/{as_of_date}     every file for that release; this keeps the
                                                  state-level fixed broadband CSVs for each capacity state
- downloads/downloadFile/availability/{file_id}   one ZIP per state and technology

The ZIPs go to data/raw/fcc/locations/<ST>/; `make fcc-locations` unzips them. The FCC limits how often
the API may be called, so this waits between calls and stops at the first refusal it can't wait out.
The API's answers never get printed whole, so a token can't end up in your terminal history.

BEAD: BroadbandExpanded (ACLP at New York Law School) publishes its compilation of state BEAD final
proposals as plain downloads with no sign-in, asking only for attribution (in the README). The URLs are
in config/weights.yaml (bead.download), dated with the version they hold.

A file that is already there is skipped, so running it again only fills gaps.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

from smm.bead import RAW_BEAD
from smm.locations import LOCATIONS_DIR
from smm.paths import config

FCC_API = "https://broadbandmap.fcc.gov/api/public/map"
USER_AGENT = "starlink-market-model/0.1 (personal research; FCC public data API)"
STATE_FIPS = {"WA": "53", "GA": "13", "AK": "02", "OR": "41", "CA": "06", "FL": "12", "NC": "37", "TX": "48"}
PAUSE_SECONDS = 6.5          # stay under about 10 calls a minute
RETRY_429_SECONDS = 65


class FetchError(Exception):
    """A download can't go on; the message says why and what to do."""


def _get(client: httpx.Client, url: str, headers: dict, pause: float, **kw) -> httpx.Response:
    for attempt in range(3):
        r = client.get(url, headers=headers, **kw)
        time.sleep(pause)
        if r.status_code == 429 and attempt < 2:
            print(f"  The FCC asked us to slow down; waiting {RETRY_429_SECONDS} s")
            time.sleep(RETRY_429_SECONDS if pause else 0)
            continue
        return r
    return r


def _check(r: httpx.Response, what: str) -> None:
    if r.status_code in (401, 403):
        raise FetchError(f"The FCC refused {what} (HTTP {r.status_code}). Check FCC_USERNAME (your FCC account's "
                         "email) and FCC_API_TOKEN (Manage API Access on broadbandmap.fcc.gov) in .env: the same values "
                         "as the GitHub secrets.")
    if r.status_code == 429:
        raise FetchError(f"The FCC is still limiting calls for {what} (HTTP 429). Wait a few minutes and run it "
                         "again; finished files are kept.")
    if r.status_code != 200:
        raise FetchError(f"The FCC answered HTTP {r.status_code} for {what}.")


def _json(r: httpx.Response, what: str) -> list[dict]:
    try:
        body = r.json()
    except ValueError:
        raise FetchError(f"The FCC's answer for {what} wasn't JSON (it began with "
                         f"{r.headers.get('content-type', 'unknown type')}).") from None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        keys = sorted(body)[:10] if isinstance(body, dict) else type(body).__name__
        raise FetchError(f"The FCC's answer for {what} has no data list (keys: {keys}).")
    return data


def _field(row: dict, *names: str) -> str:
    """First of these fields present in an API row, as lower-case text ('' if none)."""
    for n in names:
        if row.get(n) not in (None, ""):
            return str(row[n]).strip()
    return ""


def pick_location_files(rows: list[dict], fips: dict[str, str]) -> dict[str, list[dict]]:
    """State-level fixed broadband availability CSVs for the wanted states, one per technology."""
    want = {v: k for k, v in fips.items()}
    out: dict[str, list[dict]] = {st: [] for st in fips}
    for r in rows:
        if _field(r, "category").lower() != "state":
            continue
        if "fixed" not in _field(r, "technology_type").lower():
            continue
        ftype = _field(r, "file_type").lower()
        if ftype and ftype != "csv":
            continue
        name = _field(r, "file_name").lower()
        if "summary" in _field(r, "subcategory").lower() or "summary" in name:
            continue
        st = want.get(_field(r, "state_fips").zfill(2))
        if st:
            out[st].append(r)
    return out


def describe(rows: list[dict]) -> str:
    """What the listing holds, for an error message when nothing matched."""
    seen = sorted({(_field(r, "category"), _field(r, "subcategory"), _field(r, "technology_type"),
                    _field(r, "file_type")) for r in rows})[:25]
    return "; ".join(" / ".join(x or "-" for x in s) for s in seen)


def stream_to(client: httpx.Client, url: str, headers: dict, dest: Path, pause: float) -> int:
    """Download to dest via a .part file, checking the length when the server gives one."""
    part = dest.with_name(dest.name + ".part")
    for attempt in range(3):
        with client.stream("GET", url, headers=headers) as r:
            if r.status_code == 429 and attempt < 2:
                r.read()
                print(f"  The FCC asked us to slow down; waiting {RETRY_429_SECONDS} s")
                time.sleep(RETRY_429_SECONDS if pause else 0)
                continue
            _check(r, dest.name)
            expected = int(r.headers.get("content-length") or 0)
            got = 0
            with open(part, "wb") as fh:
                for chunk in r.iter_bytes(1 << 20):
                    fh.write(chunk)
                    got += len(chunk)
            break
    time.sleep(pause)
    if expected and got != expected:
        part.unlink(missing_ok=True)
        raise FetchError(f"{dest.name}: got {got:,} bytes, expected {expected:,}. Run it again.")
    with open(part, "rb") as fh:
        magic = fh.read(4)
    if dest.suffix == ".zip" and magic[:2] != b"PK":
        part.unlink(missing_ok=True)
        raise FetchError(f"{dest.name} isn't a ZIP file; the FCC may have sent an error page instead.")
    if dest.suffix == ".parquet" and magic != b"PAR1":
        part.unlink(missing_ok=True)
        raise FetchError(f"{dest.name} isn't a parquet file; the site may have sent a web page instead.")
    part.rename(dest)
    return got


def fetch_fcc(cfg: dict, env: dict, client: httpx.Client, root: Path = LOCATIONS_DIR, list_only: bool = False,
              pause: float = PAUSE_SECONDS) -> dict:
    user, token = env.get("FCC_USERNAME"), env.get("FCC_API_TOKEN")
    if not (user and token):
        raise FetchError("Set FCC_USERNAME and FCC_API_TOKEN in .env (the same values as the GitHub secrets). "
                         "See .env.example.")
    as_of = str(cfg["fcc"]["as_of"])
    states = [s.upper() for s in cfg["capacity"]["states"]]
    unknown = [s for s in states if s not in STATE_FIPS]
    if unknown:
        raise FetchError(f"Add the FIPS code of {unknown} to STATE_FIPS in smm/fetch_raw.py.")
    headers = {"username": user, "hash_value": token, "User-Agent": USER_AGENT}

    r = _get(client, f"{FCC_API}/listAsOfDates", headers, pause)
    _check(r, "the list of release dates")
    dates = {str(d.get("as_of_date", ""))[:10] for d in _json(r, "the list of release dates")
             if str(d.get("data_type", "")).lower() == "availability"}
    if as_of not in dates:
        raise FetchError(f"fcc.as_of is {as_of}, but the FCC lists availability releases {sorted(dates)[-4:]}.")

    url = f"{FCC_API}/downloads/listAvailabilityData/{as_of}"
    r = _get(client, url, headers, pause)
    if r.status_code == 400:      # if the API wants the listing narrowed, narrow it; filtering is done here anyway
        r = _get(client, url, headers, pause, params={"category": "State", "technology_type": "Fixed Broadband"})
    _check(r, f"the file list for {as_of}")
    rows = _json(r, f"the file list for {as_of}")
    picked = pick_location_files(rows, {st: STATE_FIPS[st] for st in states})
    for st, files in picked.items():
        if not files:
            raise FetchError(f"No state-level fixed broadband files for {st} among {len(rows):,} listed files. "
                             f"The listing holds (category / subcategory / technology / file type): {describe(rows)}")
    report = {}
    for st, files in picked.items():
        folder = root / st
        folder.mkdir(parents=True, exist_ok=True)
        print(f"{st}: {len(files)} files")
        got = []
        for f in sorted(files, key=lambda x: _field(x, "file_name")):
            name = _field(f, "file_name") or f"bdc_{STATE_FIPS[st]}_{_field(f, 'technology_code')}_fixed_broadband"
            dest = folder / (name if name.lower().endswith(".zip") else name + ".zip")
            tech = _field(f, "technology_code_desc", "technology_code")
            rows_n = _field(f, "record_count")
            line = f"  {dest.name}  ({tech}{', ' + format(int(rows_n), ',') + ' rows' if rows_n.isdigit() else ''})"
            if list_only:
                print(line)
                continue
            if dest.exists() and dest.stat().st_size > 0:
                print(line + "  already here")
                got.append(dest)
                continue
            file_id = _field(f, "file_id")
            if not file_id:
                raise FetchError(f"The listing gives no file_id for {dest.name}.")
            n = stream_to(client, f"{FCC_API}/downloads/downloadFile/availability/{file_id}", headers, dest, pause)
            print(line + f"  {n / 1e6:,.0f} MB")
            got.append(dest)
        report[st] = got
    techs = {st: {_field(f, "technology_code") for f in files} for st, files in picked.items()}
    for st, codes in techs.items():
        if codes and "61" not in codes:
            print(f"WARNING: no Non-geostationary Satellite (61) file for {st}; Starlink's homes come from it")
    return report


def fetch_bead(cfg: dict, client: httpx.Client, raw: Path = RAW_BEAD, pause: float = 1.0) -> dict:
    raw.mkdir(parents=True, exist_ok=True)
    out = {}
    for key, url in cfg["bead"]["download"]["files"].items():
        dest = raw / f"{cfg['bead']['files'][key]}.parquet"
        if dest.exists() and dest.stat().st_size > 0:
            print(f"  {dest.name} already here")
            out[key] = dest
            continue
        n = stream_to(client, url, {"User-Agent": USER_AGENT}, dest, pause)
        print(f"  {dest.name}  {n / 1e6:,.1f} MB  (from {url.rsplit('/', 1)[-1]})")
        out[key] = dest
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download the capacity model's raw files.")
    ap.add_argument("what", choices=["fcc", "bead", "all"])
    ap.add_argument("--list", action="store_true", help="FCC: list the files that would be downloaded")
    args = ap.parse_args(argv)
    cfg = config()
    try:
        with httpx.Client(timeout=httpx.Timeout(60, read=600), follow_redirects=True) as client:
            if args.what in ("bead", "all"):
                print(f"BEAD awards (BroadbandExpanded, version {cfg['bead']['download']['version']}):")
                fetch_bead(cfg, client)
            if args.what in ("fcc", "all"):
                print(f"FCC location files as of {cfg['fcc']['as_of']}:")
                fetch_fcc(cfg, os.environ, client, list_only=args.list)
    except FetchError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    except httpx.HTTPError as e:
        print(f"Stopped: network error ({type(e).__name__}). Finished files are kept; run it again.", file=sys.stderr)
        return 1
    if not args.list:
        print("Done. Next: make fcc-locations bead-profile bead")
    return 0


if __name__ == "__main__":
    sys.exit(main())
