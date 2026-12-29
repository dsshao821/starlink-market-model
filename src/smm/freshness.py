"""Weekend 6: is the committed build on the newest FCC, ACS and Ookla data?

Compares what the committed build used (site/sources/meta/build_info.csv) with the newest
release each source has published:

- Ookla: lists the public S3 bucket (no account needed) for the newest fixed-tiles quarter.
- ACS 5-year: asks the Census API whether the next vintage exists. Its variable metadata needs
  no API key.
- FCC National Broadband Map: lists the published "as of" dates through the FCC's public data
  API, which needs an FCC account's username and API token (FCC_USERNAME and FCC_API_TOKEN in the
  environment). Without them the FCC is reported as not checked, with the next as-of date to expect.

Nothing here downloads data or changes the build. `--write` saves docs/freshness.json and the
README badge docs/freshness.svg; `--issue-body` writes the text for the monthly GitHub issue.

    python -m smm.freshness                      # print the report
    python -m smm.freshness --write              # and save docs/freshness.json + docs/freshness.svg

Exit code 0 when every source could be checked (or skipped for want of a token), 2 when a check failed.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from html import escape
from pathlib import Path

import httpx

from smm.paths import ROOT

BUILD_INFO = ROOT / "site" / "sources" / "meta" / "build_info.csv"
REPORT_JSON = ROOT / "docs" / "freshness.json"
BADGE_SVG = ROOT / "docs" / "freshness.svg"

OOKLA_LIST = "https://ookla-open-data.s3.us-west-2.amazonaws.com/"
OOKLA_PREFIX = "parquet/performance/type=fixed/"
ACS_PROBE = "https://api.census.gov/data/{year}/acs/acs5/variables/B19013_001E.json"
FCC_AS_OF_DATES = "https://broadbandmap.fcc.gov/api/public/map/listAsOfDates"

# A source is in one of these states. Only "update_available" opens the monthly issue,
# and only "error" fails the check.
CURRENT, UPDATE, NOT_CHECKED, ERROR = "current", "update_available", "not_checked", "error"

TIMEOUT = 30


# ---------- what the build used ----------

def read_build_info(path: Path = BUILD_INFO) -> dict:
    with open(path, newline="") as fh:
        return next(csv.DictReader(fh))


def parse_acs_vintage(text: str) -> int:
    """'2020-2024 5-year' -> 2024 (the API names a 5-year release by its last year)."""
    m = re.search(r"(\d{4})\s*5-year", text) or re.search(r"(\d{4})\D*$", text)
    if not m:
        raise ValueError(f"can't read an ACS vintage from {text!r}")
    return int(m.group(1))


def parse_quarter(text: str) -> tuple[int, int]:
    """'2026 Q3' -> (2026, 3)."""
    m = re.fullmatch(r"\s*(\d{4})\s*Q([1-4])\s*", text)
    if not m:
        raise ValueError(f"can't read a quarter from {text!r}")
    return int(m.group(1)), int(m.group(2))


def next_fcc_as_of(as_of: dt.date) -> dt.date:
    """The FCC collects as of June 30 and December 31."""
    return dt.date(as_of.year, 12, 31) if as_of.month <= 6 else dt.date(as_of.year + 1, 6, 30)


# ---------- the newest release of each source ----------

def ookla_quarters(listing_xml: str) -> list[tuple[int, int]]:
    """Quarters that have a fixed-tiles parquet file, from an S3 ListObjectsV2 response."""
    keys = re.findall(r"<Key>([^<]+)</Key>", listing_xml)
    found = set()
    for k in keys:
        m = re.search(r"year=(\d{4})/quarter=([1-4])/[^/]+\.parquet$", k)
        if m:
            found.add((int(m.group(1)), int(m.group(2))))
    return sorted(found)


def check_ookla(client: httpx.Client, in_build: str) -> dict:
    out = {"source": "ookla", "name": "Ookla open data, fixed tiles", "in_build": in_build}
    try:
        built = parse_quarter(in_build)
        keys_xml, token = "", None
        while True:  # one page holds 1,000 keys, so this is one request for years to come
            params = {"list-type": "2", "prefix": OOKLA_PREFIX}
            if token:
                params["continuation-token"] = token
            r = client.get(OOKLA_LIST, params=params)
            r.raise_for_status()
            keys_xml += r.text
            m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", r.text)
            if not m:
                break
            token = m.group(1)
        quarters = ookla_quarters(keys_xml)
        if not quarters:
            raise ValueError("the bucket listing had no fixed-tiles files")
        latest = quarters[-1]
    except (httpx.HTTPError, ValueError) as e:
        return {**out, "state": ERROR, "note": f"Couldn't list the Ookla bucket: {e}"}
    out["latest"] = f"{latest[0]} Q{latest[1]}"
    if latest > built:
        return {**out, "state": UPDATE,
                "config_change": f"ookla.year: {latest[0]} and ookla.quarter: {latest[1]}",
                "note": f"Ookla {out['latest']} is out; the build uses {in_build}."}
    return {**out, "state": CURRENT}


def check_acs(client: httpx.Client, in_build: str, look_ahead: int = 2) -> dict:
    out = {"source": "acs", "name": "Census ACS 5-year", "in_build": in_build}
    try:
        built = parse_acs_vintage(in_build)
    except ValueError as e:
        return {**out, "state": ERROR, "note": str(e)}
    latest = built
    for year in range(built + 1, built + 1 + look_ahead):
        try:
            r = client.get(ACS_PROBE.format(year=year))
        except httpx.HTTPError as e:
            return {**out, "state": ERROR, "note": f"Census API didn't answer for {year}: {e}"}
        if r.status_code in (400, 404):
            break
        if r.status_code != 200:
            return {**out, "state": ERROR, "note": f"Census API answered HTTP {r.status_code} for {year}."}
        try:
            released = r.json().get("name") == "B19013_001E"
        except ValueError:
            released = False
        if not released:
            break
        latest = year
    out["latest"] = f"{latest - 4}-{latest} 5-year"
    if latest > built:
        return {**out, "state": UPDATE, "config_change": f"acs.vintage: {latest}",
                "note": f"ACS {out['latest']} is out; the build uses {in_build}."}
    return {**out, "state": CURRENT}


def fcc_latest_as_of(payload: dict) -> dt.date:
    """Newest availability as-of date in a listAsOfDates response."""
    dates = [dt.date.fromisoformat(str(row["as_of_date"])[:10])
             for row in payload.get("data", [])
             if str(row.get("data_type", "")).lower() == "availability" and row.get("as_of_date")]
    if not dates:
        raise ValueError("no availability dates in the FCC response")
    return max(dates)


def check_fcc(client: httpx.Client, in_build: str, username: str | None, token: str | None) -> dict:
    out = {"source": "fcc", "name": "FCC National Broadband Map", "in_build": in_build}
    try:
        built = dt.date.fromisoformat(in_build)
    except ValueError:
        return {**out, "state": ERROR, "note": f"build_info has no usable fcc_as_of ({in_build!r})."}
    expected = next_fcc_as_of(built)
    if not (username and token):
        return {**out, "state": NOT_CHECKED,
                "note": (f"Not checked: set FCC_USERNAME and FCC_API_TOKEN to check. The next release "
                         f"will be as of {expected.isoformat()}.")}
    try:
        r = client.get(FCC_AS_OF_DATES, headers={"username": username, "hash_value": token})
        r.raise_for_status()
        latest = fcc_latest_as_of(r.json())
    except (httpx.HTTPError, ValueError, KeyError) as e:
        # never echo the response: an auth error page could repeat the token
        return {**out, "state": ERROR, "note": f"FCC API check failed ({type(e).__name__})."}
    out["latest"] = latest.isoformat()
    if latest > built:
        return {**out, "state": UPDATE, "config_change": f'fcc.as_of: "{latest.isoformat()}"',
                "note": f"FCC data as of {latest.isoformat()} is out; the build uses {in_build}."}
    return {**out, "state": CURRENT}


# ---------- report, badge and issue ----------

def overall(sources: list[dict]) -> str:
    states = {s["state"] for s in sources}
    if UPDATE in states:
        return UPDATE
    if ERROR in states:
        return ERROR
    return CURRENT


def run_checks(info: dict, today: dt.date, client: httpx.Client | None = None,
               env: dict | None = None) -> dict:
    env = os.environ if env is None else env
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        sources = [
            check_fcc(client, info.get("fcc_as_of", ""), env.get("FCC_USERNAME"), env.get("FCC_API_TOKEN")),
            check_acs(client, info["acs_vintage"]),
            check_ookla(client, info["ookla_quarter"]),
        ]
    finally:
        if own:
            client.close()
    return {"checked_on": today.isoformat(), "build_date": info["built_on"],
            "status": overall(sources), "sources": sources}


def badge_text(report: dict) -> tuple[str, str]:
    """(message, colour) for the README badge."""
    if report["status"] == "pending":
        return "not checked yet", "#9f9f9f"
    when = dt.date.fromisoformat(report["checked_on"]).strftime("%b %Y")
    updates = [s for s in report["sources"] if s["state"] == UPDATE]
    if updates:
        names = ", ".join({"fcc": "FCC", "acs": "ACS", "ookla": "Ookla"}[s["source"]] for s in updates)
        return f"new {names} data ({when})", "#dfb317"
    if report["status"] == ERROR:
        return f"check failed ({when})", "#e05d44"
    if any(s["state"] == NOT_CHECKED for s in report["sources"]):
        return f"current, FCC unchecked ({when})", "#97ca00"
    return f"current ({when})", "#4c1"


def _text_width(text: str) -> int:
    # rough Verdana 11px widths, close enough for a badge
    narrow = set("ijl.,:;'|!() ")
    wide = set("mwMW")
    return int(sum(4 if c in narrow else 10 if c in wide else 7 for c in text)) + 10


def badge_svg(report: dict, label: str = "data") -> str:
    message, colour = badge_text(report)
    lw, mw = _text_width(label), _text_width(message)
    w = lw + mw
    label_e, message_e = escape(label), escape(message)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" '
        f'aria-label="{label_e}: {message_e}"><title>{label_e}: {message_e}</title>'
        f'<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        f'<stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{mw}" height="20" fill="{colour}"/>'
        f'<rect width="{w}" height="20" fill="url(#s)"/></g>'
        f'<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" '
        f'font-size="11"><text x="{lw / 2:.1f}" y="14">{label_e}</text>'
        f'<text x="{lw + mw / 2:.1f}" y="14">{message_e}</text></g></svg>\n'
    )


STATE_WORDS = {"pending": "not checked yet", CURRENT: "current", UPDATE: "newer release out", NOT_CHECKED: "not checked", ERROR: "check failed"}


def markdown(report: dict) -> str:
    lines = [f"Data check on {report['checked_on']} (build from {report['build_date']}): "
             f"**{STATE_WORDS.get(report['status'], report['status'])}**", "",
             "| Source | In the build | Newest published | State |", "| --- | --- | --- | --- |"]
    for s in report["sources"]:
        lines.append(f"| {s['name']} | {s['in_build'] or 'not recorded'} | {s.get('latest', '?')} | "
                     f"{STATE_WORDS[s['state']]} |")
    notes = [f"- {s['note']}" for s in report["sources"] if s.get("note")]
    if notes:
        lines += ["", *notes]
    return "\n".join(lines)


def issue_title(report: dict) -> str:
    short = {"fcc": "FCC as of {}", "acs": "ACS {}", "ookla": "Ookla {}"}
    new = [short[s["source"]].format(s["latest"]) for s in report["sources"] if s["state"] == UPDATE]
    return "New source data: " + "; ".join(new) if new else "Source data is current"


def issue_body(report: dict) -> str:
    changes = [s["config_change"] for s in report["sources"] if s.get("config_change")]
    steps = "\n".join(f"- `{c}`" for c in changes)
    return f"""{markdown(report)}

### Rebuild

The rebuild workflow starts on its own after this check: it downloads the new releases, checks them against
`config/contracts.yaml`, rebuilds the model and opens a pull request with the new site data and these settings:
{steps}

Read the tier changes and the contract findings in that pull request, update any MCP eval number that moved for a
real reason, and merge it to update the site (when `SITE_AUTO_DEPLOY` isn't `false`). If the rebuild fails, it opens
an issue labelled `pipeline-alert` saying why. To rebuild by hand instead: set the values above in
`config/weights.yaml` and run `make pipeline-latest` (or the old way, `make fetch-raw` then `make rebuild`).

_Opened by the monthly `data-check` workflow. It updates this issue while a newer release is waiting and closes it once the build catches up._
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true", help="save docs/freshness.json and docs/freshness.svg")
    ap.add_argument("--issue-body", type=Path, help="also write the monthly issue text to this file")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=None)
    args = ap.parse_args(argv)

    today = args.today or dt.datetime.now(dt.timezone.utc).date()
    report = run_checks(read_build_info(), today)
    print(markdown(report))
    if args.write:
        REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
        REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n")
        BADGE_SVG.write_text(badge_svg(report))
        print(f"\nWrote {REPORT_JSON.name} and {BADGE_SVG.name} in {BADGE_SVG.parent}")
    if args.issue_body:
        args.issue_body.write_text(issue_body(report))
    if gh_out := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_out, "a") as fh:
            fh.write(f"status={report['status']}\n")
            fh.write(f"title={issue_title(report)}\n")
    return 2 if any(s["state"] == ERROR for s in report["sources"]) else 0


if __name__ == "__main__":
    sys.exit(main())
