"""Pull county-level ACS 5-year tables from the Census API into parquet.

Each variable's label is checked against the API's own variable list before use,
so a code that means something else in a new vintage fails loudly instead of quietly.
"""
import os
import sys

import duckdb
import httpx

from smm.paths import PROCESSED, config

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


def check_labels(client: httpx.Client, year: int) -> None:
    for code, (_, must_contain) in VARIABLES.items():
        r = client.get(f"{BASE.format(year=year)}/variables/{code}.json")
        r.raise_for_status()
        meta = r.json()
        text = f"{meta.get('label', '')} {meta.get('concept', '')}".lower()
        if must_contain not in text:
            sys.exit(f"{code} label is '{meta.get('label')}', expected it to mention '{must_contain}'")


def fetch(client: httpx.Client, year: int, key: str) -> list[list[str]]:
    params = {"get": "NAME," + ",".join(VARIABLES), "for": "county:*", "key": key}
    r = client.get(BASE.format(year=year), params=params)
    r.raise_for_status()
    return r.json()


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


def main() -> None:
    key = os.environ.get("CENSUS_API_KEY")
    if not key:
        sys.exit("Set CENSUS_API_KEY in .env (see .env.example)")
    year = config()["acs"]["vintage"]
    PROCESSED.mkdir(parents=True, exist_ok=True)
    out = PROCESSED / "acs_county.parquet"
    with httpx.Client(timeout=60) as client:
        check_labels(client, year)
        n = to_parquet(fetch(client, year, key), out)
    print(f"Wrote {n} counties to {out}")


if __name__ == "__main__":
    main()
