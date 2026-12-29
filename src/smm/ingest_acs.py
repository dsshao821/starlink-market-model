"""Pull county-level ACS 5-year tables from the Census API into parquet.

Each variable's label is checked against the API's own variable list before use,
so a code that means something else in a new vintage fails loudly instead of quietly.

    python -m smm.ingest_acs                       # acs.vintage from config -> acs_county.parquet
    python -m smm.ingest_acs --pre-starlink        # competition.pre_starlink_acs_vintage -> acs_county_pre_starlink.parquet
"""
import argparse
import csv
import os
import sys
import time

import duckdb
import httpx

from smm.paths import CT_CROSSWALK, PROCESSED, config

# code -> (column name, word that must appear in the Census label)
VARIABLES = {
    "B19013_001E": ("median_hh_income", "median household income"),
    "B28002_001E": ("households", "total"),
    "B28002_002E": ("hh_with_subscription", "with an internet subscription"),
    "B28002_009E": ("hh_satellite", "satellite"),
    "B28002_010E": ("hh_satellite_only", "satellite"),
    "B28002_013E": ("hh_no_internet", "no internet access"),
}

BASE = "https://api.census.gov/data/{year}/acs/acs5"
RETRY_WAITS = (10, 30)   # seconds before the second and third tries


def get(client: httpx.Client, url: str, waits=RETRY_WAITS, **kw) -> httpx.Response:
    """GET with two retries on a timeout, a dropped connection or a 5xx. The Census API can take over a
    minute to answer the all-counties query, and sometimes doesn't answer at all.

    An error status is raised without the query string, which holds the API key: the pipeline copies a failed
    step's last lines into reports, issues and pull request comments."""
    for attempt in range(len(waits) + 1):
        try:
            r = client.get(url, **kw)
            if r.status_code < 500 or attempt == len(waits):
                if not r.is_success:
                    raise httpx.HTTPStatusError(
                        f"Census API answered HTTP {r.status_code} for {r.request.url.copy_with(query=None)}",
                        request=r.request, response=r)
                return r
            print(f"  Census API answered HTTP {r.status_code}; trying again in {waits[attempt]} s")
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if attempt == len(waits):
                raise
            print(f"  Census API didn't answer ({type(e).__name__}); trying again in {waits[attempt]} s")
        time.sleep(waits[attempt])
    raise AssertionError("unreachable")


def check_labels(client: httpx.Client, year: int) -> None:
    for code, (_, must_contain) in VARIABLES.items():
        r = get(client, f"{BASE.format(year=year)}/variables/{code}.json")
        meta = r.json()
        text = f"{meta.get('label', '')} {meta.get('concept', '')}".lower()
        if must_contain not in text:
            sys.exit(f"{code} label is '{meta.get('label')}', expected it to mention '{must_contain}'")


def fetch(client: httpx.Client, year: int, key: str) -> list[list[str]]:
    params = {"get": "NAME," + ",".join(VARIABLES), "for": "county:*", "key": key}
    r = get(client, BASE.format(year=year), params=params)
    return r.json()


def fetch_ct_towns(client: httpx.Client, year: int, key: str) -> list[list[str]]:
    """Connecticut towns. ACS 2022+ files their `county` as the new planning region."""
    params = {
        "get": "NAME," + ",".join(VARIABLES),
        "for": "county subdivision:*",
        "in": "state:09 county:*",
        "key": key,
    }
    r = get(client, BASE.format(year=year), params=params)
    return r.json()


def read_ct_crosswalk(path=CT_CROSSWALK) -> dict[str, str]:
    """New-geography town id (state + planning region + town) -> old county FIPS (e.g. 09001)."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter="|"))
    # columns: STATEFP, OLD_COUNTYFP, OLD_COUNTY_NAMELSAD, NEW_COUNTYFP, NEW_COUNTY_NAMELSAD, COUSUBFP, ...
    return {r[0] + r[3] + r[5]: r[0] + r[1] for r in rows[1:] if len(r) > 5}


OLD_COUNTY_NAMES = {
    "001": "Fairfield", "003": "Hartford", "005": "Litchfield", "007": "Middlesex",
    "009": "New Haven", "011": "New London", "013": "Tolland", "015": "Windham",
}


def ct_towns_to_old_counties(towns: list[list[str]], crosswalk: dict[str, str]) -> list[list[str]]:
    """Roll CT towns up to the 8 old counties that the FCC still uses.

    Counts are summed. Median income cannot be summed, so it is the household-weighted
    average of the town medians (an approximation; towns with no median are left out of it).
    """
    header, body = towns[0], towns[1:]
    idx = {h: i for i, h in enumerate(header)}
    codes = [h for h in header if h in VARIABLES]
    agg: dict[str, dict] = {}
    for row in body:
        geoid = row[idx["state"]] + row[idx["county"]] + row[idx["county subdivision"]]
        old = crosswalk.get(geoid)
        if old is None:
            sys.exit(f"CT town {row[idx['NAME']]} ({geoid}) is not in the crosswalk")
        a = agg.setdefault(old, {c: 0.0 for c in codes} | {"inc_x_hh": 0.0, "inc_hh": 0.0})
        hh = float(row[idx["B28002_001E"]])
        for c in codes:
            if c == "B19013_001E":
                continue
            v = float(row[idx[c]])
            a[c] += v if v >= 0 else 0.0
        inc = float(row[idx["B19013_001E"]]) if row[idx["B19013_001E"]] not in ("", "null") else -1.0
        if inc >= 0 and hh > 0:
            a["inc_x_hh"] += inc * hh
            a["inc_hh"] += hh
    out = [["NAME", *codes, "state", "county"]]
    for old, a in sorted(agg.items()):
        income = str(round(a["inc_x_hh"] / a["inc_hh"])) if a["inc_hh"] else "-666666666"
        vals = [income if c == "B19013_001E" else str(int(a[c])) for c in codes]
        name = f"{OLD_COUNTY_NAMES[old[2:]]} County, Connecticut"
        out.append([name, *vals, old[:2], old[2:]])
    return out


def replace_ct_regions(rows: list[list[str]], ct_old: list[list[str]]) -> list[list[str]]:
    """Swap the 9 CT planning-region rows for the 8 old-county rows, checking households still add up."""
    header = rows[0]
    si, ci = header.index("state"), header.index("county")
    hi = header.index("B28002_001E")
    regions = [r for r in rows[1:] if r[si] == "09"]
    before = sum(float(r[hi]) for r in regions)
    after = sum(float(r[ct_old[0].index("B28002_001E")]) for r in ct_old[1:])
    if before != after:
        sys.exit(f"CT households changed in the rollup: {before} planning regions vs {after} old counties")
    # ct_old shares the same column order as the county fetch because both use VARIABLES order
    cols = ct_old[0]
    order = [cols.index(h) for h in header]
    return [header] + [r for r in rows[1:] if r[si] != "09"] + [[row[i] for i in order] for row in ct_old[1:]]


def to_parquet(rows: list[list[str]], out_path) -> int:
    header, body = rows[0], rows[1:]
    con = duckdb.connect()
    cols = ", ".join(f'"{h}" VARCHAR' for h in header)
    con.execute(f"CREATE TABLE raw ({cols})")
    con.executemany(f"INSERT INTO raw VALUES ({', '.join('?' * len(header))})", body)
    renames = ", ".join(
        f'TRY_CAST(NULLIF("{code}", \'-666666666\') AS DOUBLE) AS {name}'
        for code, (name, _) in VARIABLES.items()
    )
    con.execute(
        f"""
        COPY (
            SELECT state || county AS county_fips, NAME AS county_name, {renames}
            FROM raw
        ) TO '{out_path}' (FORMAT parquet)
        """
    )
    return len(body)


# ACS files Connecticut by planning region from the 2022 vintage on; earlier ones use the 8 old counties.
FIRST_CT_REGION_VINTAGE = 2022


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Pull ACS county tables")
    ap.add_argument("--pre-starlink", action="store_true",
                    help="pull competition.pre_starlink_acs_vintage instead (for the conversion-target flag)")
    args = ap.parse_args(argv)
    key = os.environ.get("CENSUS_API_KEY")
    if not key:
        sys.exit("Set CENSUS_API_KEY in .env (see .env.example)")
    cfg = config()
    if args.pre_starlink:
        year, out = int(cfg["competition"]["pre_starlink_acs_vintage"]), PROCESSED / "acs_county_pre_starlink.parquet"
    else:
        year, out = int(cfg["acs"]["vintage"]), PROCESSED / "acs_county.parquet"
    PROCESSED.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=httpx.Timeout(30, read=180)) as client:
        check_labels(client, year)
        rows = fetch(client, year, key)
        if year >= FIRST_CT_REGION_VINTAGE:
            towns = fetch_ct_towns(client, year, key)
            rows = replace_ct_regions(rows, ct_towns_to_old_counties(towns, read_ct_crosswalk()))
        n = to_parquet(rows, out)
    print(f"Wrote {n} counties ({year - 4}-{year} 5-year) to {out}")


if __name__ == "__main__":
    main()
