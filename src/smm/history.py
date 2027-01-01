"""County coverage and tier by FCC release, for the "what changed" view (the MCP tool what_changed).

    make history                      # add or replace the release just built (data/processed)
    make history BUILDS=builds        # also take every release on a data-builds checkout

Writes site/sources/counties/county_history.csv, one row per (release, county). Releases already in the
file are kept unless this run has them, so a rebuild adds its release without needing the older ones.
The tier is the one before the capacity check: older releases have no capacity model, so no Hold.

It also writes county_provider_history.csv, one row per (release, county, terrestrial provider), so that
what_changed can flag a county where a large provider stopped being reported.
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb

from smm.paths import PROCESSED, ROOT, config

OUT = ROOT / "site" / "sources" / "counties" / "county_history.csv"
SHARES = ("share_terrestrial_100_20", "share_cable_100_20", "share_fiber_100_20", "share_fixed_wireless_100_20")
PROVIDERS_OUT = OUT.with_name("county_provider_history.csv")
PROVIDER_COLUMNS = ("release", "county_fips", "provider", "coverage")
# A provider is "large" from LARGE of a county's homes, and "dropped" when it then has under KEPT of that.
# Rows below their product can't change either answer, so they aren't kept.
LARGE = 0.10
KEPT = 0.25
COLUMNS = ("release", "county_fips", "county_name", "households", *SHARES, "tier")


def read_score(path: Path, release: str) -> list[dict]:
    """The history rows of one release's county score parquet."""
    cols = ["county_fips", "county_name", "CAST(round(households) AS BIGINT) AS households",
            *(f"round({c}, 4) AS {c}" for c in SHARES), "tier"]
    p = str(path).replace("'", "''")
    rel = duckdb.connect().execute(f"SELECT {', '.join(cols)} FROM read_parquet('{p}')")
    names = [d[0] for d in rel.description]
    return [{"release": release} | dict(zip(names, r)) for r in rel.fetchall()]


def read_providers(path: Path, release: str) -> list[dict]:
    """The provider history rows of one release's county providers parquet."""
    p = str(path).replace("'", "''")
    rows = duckdb.connect().execute(
        f"SELECT county_fips, provider, round(coverage, 4) FROM read_parquet('{p}') "
        f"WHERE kind = 'terrestrial' AND coverage >= {LARGE * KEPT}").fetchall()
    return [dict(zip(PROVIDER_COLUMNS, (release, *r))) for r in rows]


def _merge(out: Path, new: dict[str, list[dict]], columns: tuple, order: tuple) -> list[str]:
    """Replace the releases in new and keep the rest. Returns the releases now in the file."""
    rows = []
    if out.exists():
        with open(out, newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if r["release"] not in new]
    for added in new.values():
        rows += added
    rows.sort(key=lambda r: tuple(r[k] for k in order))
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return sorted({r["release"] for r in rows})


def write_history(new: dict[str, Path], out: Path = OUT) -> list[str]:
    """Put each release's rows ({as-of date: county score parquet}) into out, and its providers
    (county_providers.parquet beside the score) into the provider history next to it."""
    providers = {r: read_providers(p.with_name("county_providers.parquet"), r) for r, p in new.items()}
    _merge(out.with_name(PROVIDERS_OUT.name), providers, PROVIDER_COLUMNS, ("release", "county_fips", "provider"))
    return _merge(out, {r: read_score(p, r) for r, p in new.items()}, COLUMNS, ("release", "county_fips"))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--builds", type=Path, help="a data-builds checkout: take every release on it")
    args = ap.parse_args(argv)
    new: dict[str, Path] = {}
    if args.builds:
        for p in sorted((args.builds / "releases").glob("release=*/county_score.parquet")):
            new[p.parent.name.removeprefix("release=")] = p
        if not new:
            raise SystemExit(f"No releases/release=*/county_score.parquet under {args.builds}.")
    current = PROCESSED / "county_score_v1.parquet"
    if current.exists():   # what was just built wins over the published copy of the same release
        new[str(config()["fcc"]["as_of"])] = current
    if not new:
        raise SystemExit(f"{current} is missing. Run `make score`, or pass --builds.")
    print(f"Wrote {OUT}: releases {', '.join(write_history(new))}")


if __name__ == "__main__":
    main()
