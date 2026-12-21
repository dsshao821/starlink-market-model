"""Weekend 6: a daily count of Starlink satellites by orbital shell, from CelesTrak.

Downloads CelesTrak's Starlink GP set (CSV) once and keeps only counts derived from it:

- starlink_daily.csv           one row per day: satellites listed, how many are at operating
                               altitude, and how many of those sit in each inclination band
- starlink_shells_latest.csv   today's satellites by inclination band and 50 km altitude band

The capacity model (milestone 7) uses the inclination bands to estimate how many satellites
pass over each latitude. The raw element sets aren't stored.

CelesTrak's usage policy (celestrak.org/usage-policy.php, read 2026-12-21) shapes this:
GP data updates every 2 hours and each update may be downloaded once, so this refuses to run
again within `celestrak.min_hours_between_downloads` of the last download; it asks for CSV
(about a third of JSON's size) with compression; and it stops at the first non-200 answer
without retrying and fails, so a person sees it.

    python -m smm.celestrak --out DIR
"""
import argparse
import csv
import datetime as dt
import io
import math
import sys
from pathlib import Path

import httpx

from smm.paths import config

MU_KM3_S2 = 398600.4418      # Earth's gravitational parameter
EARTH_RADIUS_KM = 6378.137   # equatorial radius
NEEDED = ("OBJECT_NAME", "EPOCH", "MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "NORAD_CAT_ID")
USER_AGENT = "starlink-market-model/0.1 (daily snapshot, once a day)"

DAILY_CSV = "starlink_daily.csv"
SHELLS_CSV = "starlink_shells_latest.csv"


class PolicyStop(Exception):
    """CelesTrak answered something other than 200: stop and tell a person."""


def mean_altitude_km(mean_motion_rev_per_day: float) -> float:
    """Height of the semi-major axis above the equator, from the mean motion."""
    n = mean_motion_rev_per_day * 2 * math.pi / 86400
    return (MU_KM3_S2 / n ** 2) ** (1 / 3) - EARTH_RADIUS_KM


def band_for(inclination: float, bands: dict) -> str:
    """Name of the inclination band the satellite falls in, e.g. '53' for 53.0 or 53.2 degrees."""
    for name, (lo, hi) in bands.items():
        if lo <= inclination < hi:
            return name
    return "other"


def parse_gp_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in NEEDED if c not in (reader.fieldnames or [])]
    if missing:
        head = text[:200].replace("\n", " ")
        raise PolicyStop(f"CelesTrak's answer isn't the GP CSV (missing {missing}). It began: {head!r}")
    rows = []
    for r in reader:
        rows.append({
            "norad_id": int(r["NORAD_CAT_ID"]),
            "name": r["OBJECT_NAME"],
            "epoch": dt.datetime.fromisoformat(r["EPOCH"]).replace(tzinfo=dt.timezone.utc),
            "inclination": float(r["INCLINATION"]),
            "altitude_km": mean_altitude_km(float(r["MEAN_MOTION"])),
        })
    return rows


def summarise(rows: list[dict], fetched_at: dt.datetime, cfg: dict) -> tuple[dict, list[dict]]:
    bands = {k: tuple(v) for k, v in cfg["inclination_bands"].items()}
    floor = cfg["operating_altitude_min_km"]
    stale_after = dt.timedelta(days=cfg["stale_epoch_days"])
    operating = [r for r in rows if r["altitude_km"] >= floor]
    daily = {
        "date": fetched_at.date().isoformat(),
        "fetched_at": fetched_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "satellites": len(rows),
        "operating": len(operating),
        "below_operating": len(rows) - len(operating),
        "stale_epochs": sum(1 for r in rows if fetched_at - r["epoch"] > stale_after),
        "newest_epoch": max(r["epoch"] for r in rows).strftime("%Y-%m-%dT%H:%M:%SZ") if rows else "",
    }
    for name in [*bands, "other"]:
        daily[f"inc_{name}"] = sum(1 for r in operating if band_for(r["inclination"], bands) == name)

    cells: dict[tuple[str, int], list[float]] = {}
    for r in rows:
        alt_band = int(r["altitude_km"] // 50 * 50)
        cells.setdefault((band_for(r["inclination"], bands), alt_band), []).append(r["inclination"])
    shells = [
        {"date": daily["date"], "inclination_band": b, "altitude_from_km": a, "altitude_to_km": a + 50,
         "satellites": len(incs), "mean_inclination": round(sum(incs) / len(incs), 2)}
        for (b, a), incs in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    ]
    return daily, shells


def last_fetch(daily_csv: Path) -> dt.datetime | None:
    if not daily_csv.exists():
        return None
    with open(daily_csv, newline="") as fh:
        times = [row["fetched_at"] for row in csv.DictReader(fh) if row.get("fetched_at")]
    if not times:
        return None
    return dt.datetime.strptime(max(times), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def download(client: httpx.Client, url: str) -> str:
    """One GET. Any answer but 200 raises PolicyStop: no retry, per CelesTrak's policy."""
    r = client.get(url, headers={"User-Agent": USER_AGENT, "Accept": "text/csv"})
    if r.status_code != 200:
        advice = {
            403: "CelesTrak refused (403). It allows one download per 2-hour update and may block an IP "
                 "that keeps asking. GitHub runners share IPs, so someone else may have used this update.",
            404: "CelesTrak says the URL is wrong (404). Fix celestrak.url before running again.",
            301: "CelesTrak moved the URL (301). Update celestrak.url; requesting the old one won't work.",
            500: "CelesTrak is overloaded (500). Wait at least 15 minutes.",
            503: "CelesTrak is overloaded (503). Wait at least 15 minutes.",
        }.get(r.status_code, "Stopping, as CelesTrak's policy asks for any non-200 answer.")
        raise PolicyStop(f"HTTP {r.status_code}. {advice} Server said: {r.text[:300]!r}")
    return r.text


def append_daily(path: Path, row: dict) -> None:
    rows = []
    if path.exists():
        with open(path, newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if r["date"] != row["date"]]  # one row per day
    rows.append({k: str(v) for k, v in row.items()})
    fields = list(row)
    for r in rows:  # keep columns added later at the end, never drop old ones
        fields += [k for k in r if k not in fields]
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: r["date"]))


def write_shells(path: Path, shells: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(shells[0]) if shells else ["date"])
        w.writeheader()
        w.writerows(shells)


def snapshot(out: Path, cfg: dict, now: dt.datetime, client: httpx.Client) -> str:
    out.mkdir(parents=True, exist_ok=True)
    daily_csv = out / DAILY_CSV
    last = last_fetch(daily_csv)
    wait = dt.timedelta(hours=cfg["min_hours_between_downloads"])
    if last and now - last < wait:
        return (f"Skipped: last download was at {last:%Y-%m-%d %H:%M} UTC, less than "
                f"{cfg['min_hours_between_downloads']} hours ago (CelesTrak updates GP data every 2 hours).")
    rows = parse_gp_csv(download(client, cfg["url"]))
    if not rows:
        raise PolicyStop("CelesTrak's answer had no satellites.")
    daily, shells = summarise(rows, now, cfg)
    append_daily(daily_csv, daily)
    write_shells(out / SHELLS_CSV, shells)
    bands = ", ".join(f"{k}°: {daily[f'inc_{k}']:,}" for k in cfg["inclination_bands"])
    return (f"{daily['satellites']:,} Starlink satellites listed, {daily['operating']:,} at operating altitude "
            f"({bands}). Wrote {daily_csv.name} and {SHELLS_CSV}.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Daily Starlink shell counts from CelesTrak.")
    ap.add_argument("--out", type=Path, required=True, help="folder holding starlink_daily.csv")
    args = ap.parse_args(argv)
    cfg = config()["celestrak"]
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    with httpx.Client(timeout=60, follow_redirects=False) as client:
        try:
            print(snapshot(args.out, cfg, now, client))
        except PolicyStop as e:
            print(f"Stopped: {e}", file=sys.stderr)
            return 1
        except httpx.HTTPError as e:
            print(f"Stopped: couldn't reach CelesTrak ({type(e).__name__}: {e}). Not retrying.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
