"""Write made-up site data so the site can be built without the real pipeline.

Used by CI to check that the site builds on pull requests, and handy for
previewing page changes. Every county here is fake ("Sample N County") and the
map outlines are grid squares. Never commit this output: `make site-data`
replaces it with the real export.
"""
from __future__ import annotations

import datetime as dt
import json
import random

from .export_site import (COLUMNS, COUNTY_CSV, GEOJSON, META_CSV, PROVIDER_FIELDS, PROVIDERS_CSV, build_info,
                          reason, write_csv)

FIELDS = [out for out, _ in COLUMNS.values()] + ["state", "reason"]
from .paths import config

N = 40


def sample_rows(n: int = N, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(1, n + 1):
        p = {k: round(max(rng.random(), 0.01), 3)
             for k in ("p_need", "p_ability", "p_headroom", "p_market", "p_competition")}
        fit = round(((p["p_need"] ** 0.45) * (p["p_ability"] ** 0.30) * (p["p_headroom"] ** 0.25)
                     * (p["p_competition"] ** 0.15)) ** (1 / 1.15), 3)
        cable, fiber, fw = (round(rng.uniform(0, 0.9), 4) for _ in range(3))
        sat_pre = round(rng.uniform(0.01, 0.12), 4)
        market = rng.randint(2_000, 60_000)
        income = rng.randint(32_000, 120_000)
        rows.append({
            "county_fips": f"53{2 * i + 1:03d}",
            "county_name": f"Sample {i} County, State",
            "p_market": p["p_market"], "p_need": p["p_need"], "p_ability": p["p_ability"],
            "p_headroom": p["p_headroom"], "fit": fit, "score": round(market * fit),
            "households": rng.randint(5_000, 900_000), "median_hh_income": income,
            "satellite_share": round(rng.uniform(0.01, 0.15), 4),
            "share_terrestrial_100_20": round(rng.uniform(0.5, 0.99), 4),
            "market_hh": market, "unserved_hh": round(market * rng.uniform(1, 4)),
            "rural_share_unserved": round(rng.random(), 3),
            "median_down_mbps": round(rng.uniform(40, 250), 1),
            "ookla_tests": rng.randint(200, 90_000), "has_ookla": True, "state": "WA",
            "p_competition": p["p_competition"], "competitive_pressure": round(cable + fiber + 1.5 * fw, 3),
            "share_cable_100_20": cable, "share_fiber_100_20": fiber, "share_fixed_wireless_100_20": fw,
            "share_cable_or_fiber_100_20": max(cable, fiber), "terrestrial_providers": rng.randint(0, 9),
            "wireless_carrier_providers": rng.randint(0, 3), "satellite_share_pre_starlink": sat_pre,
            "satellite_hh_pre_starlink": round(sat_pre * 20_000),
            "satellite_pre_starlink_pct": round(sat_pre / 0.12, 3),
            "conversion_target": sat_pre >= 0.09 and max(cable, fiber) < 0.5,
        })
    rows[-1].update(score=None, fit=None, p_headroom=None, p_competition=None, has_ookla=False,
                    ookla_tests=None, median_down_mbps=None, conversion_target=None)
    rows[0].update(conversion_target=True, share_cable_or_fiber_100_20=0.1)   # at least one, for page checks
    scored = sorted((r for r in rows if r["score"] is not None), key=lambda r: -r["score"])
    fits = sorted(r["fit"] for r in scored)
    for rank, r in enumerate(scored, 1):
        r["score_rank"] = rank
        r["score_pct"] = round(1 - (rank - 1) / len(scored), 3)
        r["fit_pct"] = round((fits.index(r["fit"]) + 1) / len(fits), 3)
        if r["median_hh_income"] < 40_000:
            r["tier"] = "Low priority"
        elif r["score_pct"] >= 0.75 and r["fit_pct"] >= 0.5:
            r["tier"] = "Push"
        elif (r["score_pct"] >= 0.5 and r["fit_pct"] >= 0.25) or r["fit_pct"] >= 0.75:
            r["tier"] = "Grow"
        else:
            r["tier"] = "Low priority"
    for r in rows:
        if r["score"] is None:
            r.update(tier="Insufficient data", score_rank=None, score_pct=None, fit_pct=None)
    return [{**r, "reason": reason(r, 40_000)} for r in sorted(rows, key=lambda r: r["score_rank"] or 10**6)]


def grid_geojson(rows: list[dict]) -> dict:
    feats = []
    for i, r in enumerate(rows):
        x, y = -124 + (i % 8) * 1.2, 45.5 + (i // 8) * 0.8
        ring = [[x, y], [x + 1.2, y], [x + 1.2, y + 0.8], [x, y + 0.8], [x, y]]
        feats.append({"type": "Feature",
                      "properties": {"county_fips": r["county_fips"], "name": r["county_name"]},
                      "geometry": {"type": "Polygon", "coordinates": [ring]}})
    return {"type": "FeatureCollection", "features": feats}


def sample_providers(rows: list[dict], seed: int = 7) -> list[dict]:
    """Made-up providers: a few terrestrial ones per county, and the satellite ones everywhere."""
    rng = random.Random(seed)
    out = []
    for r in rows:
        f = r["county_fips"]
        for i in range(rng.randint(1, 4)):
            out.append({"county_fips": f, "provider": f"Sample Cable {i + 1}", "kind": "terrestrial",
                        "wireless_carrier": False, "coverage": round(rng.uniform(0.05, 0.95), 3)})
        if rng.random() < 0.6:
            out.append({"county_fips": f, "provider": "Sample Wireless Carrier", "kind": "terrestrial",
                        "wireless_carrier": True, "coverage": round(rng.uniform(0.2, 0.9), 3)})
        out.append({"county_fips": f, "provider": "Starlink", "kind": "starlink", "wireless_carrier": False,
                    "coverage": 0.999})
        out.append({"county_fips": f, "provider": "Sample GSO Satellite", "kind": "gso_satellite",
                    "wireless_carrier": False, "coverage": 1.0})
    return out


def main() -> None:
    cfg = config()
    rows = sample_rows()
    write_csv(COUNTY_CSV, [{k: r.get(k) for k in FIELDS} for r in rows])
    write_csv(PROVIDERS_CSV, sample_providers(rows), PROVIDER_FIELDS)
    write_csv(META_CSV, build_info(rows, cfg, dt.date.today()))
    GEOJSON.parent.mkdir(parents=True, exist_ok=True)
    GEOJSON.write_text(json.dumps(grid_geojson(rows), separators=(",", ":")))
    print(f"Wrote {len(rows)} made-up counties for a test build. Run `make site-data` for the real thing.")


if __name__ == "__main__":
    main()
