"""A small made-up world for the weekend 7 tests: FCC location files, BEAD award files, CelesTrak shell
counts and v1 tiers for a few counties in Washington and Georgia. Nothing here is real data."""
from __future__ import annotations

import copy
import csv
import re
import zlib
from pathlib import Path

import duckdb
import h3

from smm.paths import config

AS_OF = str(config()["fcc"]["as_of"])      # the made-up files are of the configured release
AS_OF_CODE = ("J" if AS_OF[5:7] == "06" else "D") + AS_OF[2:4]      # 2026-06-30 -> J26
FIELDS = ["frn", "provider_id", "brand_name", "location_id", "technology", "max_advertised_download_speed",
          "max_advertised_upload_speed", "low_latency", "business_residential_code", "state_usps",
          "block_geoid", "h3_res8_id"]

# (name, state, county, lat, lon, unserved homes, served homes). The tiers are the counties' real v1 tiers
# in the committed build, so the made-up hexes can be laid over the real county table.
PLACES = [
    ("seattle", "WA", "53033", 47.61, -122.33, 5, 25),      # King (Grow): mostly served, small
    ("lewis", "WA", "53041", 46.55, -122.35, 800, 10),      # Lewis (Push): big unserved demand -> over -> Hold
    ("okanogan", "WA", "53047", 48.40, -119.58, 700, 0),    # Okanogan (Low priority): over, but stays Low
    ("ferry", "WA", "53019", 48.65, -118.50, 100, 0),       # Ferry (Low priority): under; window closing
    ("union", "GA", "13291", 34.83, -83.99, 700, 20),       # Union, GA (Push): over -> Hold
    ("savannah", "GA", "13051", 32.08, -81.09, 40, 400),    # Chatham, GA (Grow): well served
]
TIERS = {"53033": "Grow", "53041": "Push", "53047": "Low priority", "53019": "Low priority", "13291": "Push",
         "13051": "Grow"}
SHELLS = [  # inclination band, altitude from, satellites, mean inclination
    ("43", 550, 1800, 43.0), ("53", 550, 4400, 53.1), ("70", 550, 500, 70.0), ("97", 550, 350, 97.6),
    ("53", 300, 40, 53.1),    # still raising orbit: ignored
]


def loc_id(place: str, i: int) -> str:
    return f"{zlib.crc32(place.encode()) % 10**6:06d}{i:05d}"


def location_rows() -> dict[str, list[dict]]:
    """Rows per state, one per provider per location."""
    out: dict[str, list[dict]] = {"WA": [], "GA": []}
    for name, st, county, lat, lon, unserved, served in PLACES:
        cell = h3.latlng_to_cell(lat, lon, 8)
        block = county + "000100" + "1000"
        for i in range(unserved + served):
            lid = loc_id(name, i)
            base = {"frn": "0001234567", "location_id": lid, "business_residential_code": "R",
                    "state_usps": st, "block_geoid": block, "h3_res8_id": cell}
            out[st].append(base | {"provider_id": "430076", "brand_name": "Starlink", "technology": "61",
                                   "max_advertised_download_speed": "100", "max_advertised_upload_speed": "20",
                                   "low_latency": "1"})
            if i >= unserved:      # served: cable 300/20
                out[st].append(base | {"provider_id": "130000", "brand_name": "Some Cable", "technology": "40",
                                       "max_advertised_download_speed": "300", "max_advertised_upload_speed": "20",
                                       "low_latency": "1"})
            elif i % 4 == 0:       # some unserved homes get slow fixed wireless, which doesn't count
                out[st].append(base | {"provider_id": "140000", "brand_name": "Slow Wireless", "technology": "70",
                                       "max_advertised_download_speed": "25", "max_advertised_upload_speed": "3",
                                       "low_latency": "1"})
            elif i % 4 == 1:       # fast but high-latency terrestrial: unserved when low latency is required
                out[st].append(base | {"provider_id": "150000", "brand_name": "Laggy Fixed", "technology": "0",
                                       "max_advertised_download_speed": "100", "max_advertised_upload_speed": "20",
                                       "low_latency": "0"})
        # one business-only location in each place, which doesn't count
        out[st].append({"frn": "0001234567", "location_id": loc_id(name, 99999), "business_residential_code": "B",
                        "state_usps": st, "block_geoid": block, "h3_res8_id": cell, "provider_id": "130000",
                        "brand_name": "Some Cable", "technology": "50", "max_advertised_download_speed": "1000",
                        "max_advertised_upload_speed": "1000", "low_latency": "1"})
    return out


def write_locations(root: Path) -> Path:
    loc_root = root / "fcc" / "locations"
    for st, rows in location_rows().items():
        folder = loc_root / st
        folder.mkdir(parents=True, exist_ok=True)
        fips = {"WA": "53", "GA": "13"}[st]
        for tech_name, codes in (("NGSO_Satellite", {"61"}), ("Cable", {"40"}), ("Unlicensed_Fixed_Wireless", {"70"}),
                                 ("Other", {"0"}), ("Fiber", {"50"})):
            with open(folder / f"bdc_{fips}_{tech_name}_fixed_broadband_{AS_OF_CODE}_10dec2026.csv", "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=FIELDS)
                w.writeheader()
                w.writerows(r for r in rows if r["technology"] in codes)
    return loc_root


BEAD_AWARDS = [  # (place, first home, how many, technology code, awardee)
    # Seattle has 5 unserved homes (0-4) and 25 served: 15 of these 20 awards are at homes the FCC map already
    # lists with cable 100/20, as happens when BEAD eligibility was set on an earlier map
    ("seattle", 0, 20, 50, "Northwest Fiber Co"),
    ("lewis", 0, 100, 50, "Northwest Fiber Co"),
    ("lewis", 100, 300, 61, "Space Exploration Technologies Corp."),
    ("okanogan", 0, 50, 61, "Space Exploration Technologies Corp."),
    ("ferry", 0, 40, 50, "Northwest Fiber Co"),
    ("ferry", 40, 10, 61, "Kuiper Systems LLC"),
    ("union", 0, 200, 61, "Space Exploration Technologies Corp."),
]


def write_bead(raw: Path) -> Path:
    raw.mkdir(parents=True, exist_ok=True)
    states = {p[0]: p[1] for p in PLACES}
    ueis = {"Northwest Fiber Co": "NWFIBER00001", "Space Exploration Technologies Corp.": "SPACEX000001",
            "Kuiper Systems LLC": "KUIPER000001"}
    locs, projects = [], set()
    for place, start, n, tech, who in BEAD_AWARDS:
        st = states[place]
        pid = f"{st}-{place}-{tech}"
        projects.add((st, pid, ueis[who]))
        locs += [{"State": st, "Location ID": loc_id(place, i), "Project ID": pid, "Technology Code": str(tech),
                  "Location Classification": "unserved"} for i in range(start, start + n)]
    # 5 Starlink awards in Washington that aren't in the FCC files (a different Fabric version)
    projects.add(("WA", "WA-ghost-61", ueis["Space Exploration Technologies Corp."]))
    locs += [{"State": "WA", "Location ID": f"999{i:07d}", "Project ID": "WA-ghost-61", "Technology Code": "61",
              "Location Classification": "unserved"} for i in range(5)]
    # another state, same project id: must not leak in
    projects.add(("TX", "WA-lewis-50", "TXFIBER00001"))
    locs.append({"State": "TX", "Location ID": "123", "Project ID": "WA-lewis-50", "Technology Code": "50",
                 "Location Classification": "unserved"})
    for name, rows, fields in (
            ("LOCATION", locs, ["State", "Location ID", "Project ID", "Technology Code", "Location Classification"]),
            ("PROJECT", [{"State": s, "Project ID": p, "UEI": u} for s, p, u in sorted(projects)],
             ["State", "Project ID", "UEI"]),
            ("SUBGRANTEE", [{"State": s, "UEI": u, "UEI Name": {v: k for k, v in ueis.items()}.get(u, "Texas Fiber")}
                            for s, u in sorted({(s, u) for s, _, u in projects})], ["State", "UEI", "UEI Name"])):
        with open(raw / f"{name}.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
    return raw


def write_shells(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "inclination_band", "altitude_from_km", "altitude_to_km", "satellites", "mean_inclination"])
        for band, alt, n, inc in SHELLS:
            w.writerow(["2026-12-22", band, alt, alt + 50, n, inc])
    return path


def write_score(path: Path) -> Path:
    con = duckdb.connect()
    con.execute("CREATE TABLE s AS SELECT unnest($f) AS county_fips, unnest($t) AS tier",
                {"f": list(TIERS), "t": list(TIERS.values())})
    con.execute(f"COPY s TO '{path}' (FORMAT parquet)")
    return path


def make_config(tmp: Path) -> dict:
    cfg = copy.deepcopy(config())
    cfg["capacity"]["latitude"]["shells_file"] = str(write_shells(tmp / "celestrak" / "starlink_shells_latest.csv"))
    return cfg


def build_world(tmp: Path) -> dict:
    """Run the weekend 7 pipeline on the made-up world: locations, BEAD, hexes and county capacity."""
    from smm import bead, capacity, locations

    cfg = make_config(tmp)
    root = write_locations(tmp)
    for st in ("WA", "GA"):
        locations.build_state(st, cfg, root=root, out_dir=tmp)
    write_bead(tmp / "bead")
    bead.build(cfg, raw=tmp / "bead", out=tmp / "bead_locations.parquet")
    shells, snapshot, window = capacity.latitude_inputs(cfg)
    con = duckdb.connect()
    stats = capacity.build_parts(con, {st: tmp / f"locations_{st.lower()}.parquet" for st in ("WA", "GA")},
                                 tmp / "bead_locations.parquet", cfg, shells, window)
    con.execute(f"COPY hex_parts TO '{tmp / 'hex_capacity.parquet'}' (FORMAT parquet)")
    rows = capacity.county_capacity(con, write_score(tmp / "score.parquet"), cfg)
    capacity.write_rows(con, rows, tmp / "county_capacity.parquet")
    meta = {"states": ["WA", "GA"], "h3_resolution": 5, "fcc_as_of": AS_OF, "celestrak_snapshot": snapshot,
            "shells": [{"inclination": round(i, 2), "satellites": int(n)} for i, n in shells],
            "footprint_deg": round(window, 2), "bead": stats["bead"], "hexes": stats["hexes"]}
    (tmp / "capacity_meta.json").write_text(__import__("json").dumps(meta))
    return {"cfg": cfg, "con": con, "stats": stats, "counties": {r["county_fips"]: r for r in rows}}


def pre_capacity_dir(tmp: Path) -> Path:
    """The committed site data as a build from before the capacity model: no Hold tier and no hexes.
    A copy of committed data that already is such a build comes through unchanged."""
    import shutil

    from smm import export_site
    from smm.paths import ROOT

    out = tmp / "pre_capacity"
    shutil.copytree(ROOT / "site" / "sources", out)
    (out / "counties" / "hex_capacity.csv").unlink(missing_ok=True)
    county_csv = out / "counties" / "county_score.csv"
    with open(county_csv, newline="") as fh:
        rows = list(csv.DictReader(fh))
    added = {"capacity_modelled", "tier_v1"} | {new for new, _ in export_site.CAPACITY_COLUMNS.values()}
    tiers: dict[str, int] = {}
    for r in rows:
        r["tier"] = r.get("tier_v1") or r["tier"]
        r["reason"] = re.split(r" (?:Hold|Window closing): ", r["reason"])[0]
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    keep = [c for c in rows[0] if c not in added]
    export_site.write_csv(county_csv, [{c: r[c] for c in keep} for r in rows], keep)
    info_csv = out / "meta" / "build_info.csv"
    with open(info_csv, newline="") as fh:
        info = next(csv.DictReader(fh))
    if "hold" in info:   # capacity_info's keys are appended from "hold" on
        info = dict(list(info.items())[:list(info).index("hold")])
    info |= {"push": tiers.get("Push", 0), "grow": tiers.get("Grow", 0), "low_priority": tiers.get("Low priority", 0)}
    export_site.write_csv(info_csv, [info])
    return out


def site_data_dir(tmp: Path) -> Path:
    """The committed site data with the made-up capacity model laid over it, as `make site-data` would write it."""
    import json
    import shutil

    from smm import export_site
    from smm.paths import ROOT

    world = build_world(tmp)
    src = pre_capacity_dir(tmp)
    out = tmp / "sources"
    shutil.copytree(src, out)
    county_csv = out / "counties" / "county_score.csv"
    with open(county_csv, newline="") as fh:
        rows = list(csv.DictReader(fh))
    con = duckdb.connect()
    rel = con.execute(f"SELECT * FROM read_parquet('{tmp / 'county_capacity.parquet'}')")
    cols = [d[0] for d in rel.description]
    cap = {r[0]: dict(zip(cols, r)) for r in rel.fetchall()}
    # only the made-up counties have hexes; the rest of WA and GA would warn, so leave them out of the states check
    cfg = copy.deepcopy(world["cfg"])
    export_site.apply_capacity([r for r in rows if r["county_fips"] in cap], cap, cfg)
    for r in rows:
        if r["county_fips"] not in cap:
            export_site.apply_capacity([r], {}, cfg | {"capacity": cfg["capacity"] | {"states": []}})
    export_site.write_csv(county_csv, rows, list(rows[0]))
    export_site.write_csv(out / "counties" / "hex_capacity.csv", export_site.hex_rows(con, tmp / "hex_capacity.parquet"),
                          list(export_site.HEX_COLUMNS))
    info_csv = out / "meta" / "build_info.csv"
    with open(info_csv, newline="") as fh:
        info = next(csv.DictReader(fh))
    info |= export_site.capacity_info(rows, cfg, json.loads((tmp / "capacity_meta.json").read_text()))
    tiers = {}
    for r in rows:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    info |= {"push": tiers.get("Push", 0), "grow": tiers.get("Grow", 0), "low_priority": tiers.get("Low priority", 0)}
    export_site.write_csv(info_csv, [info])
    return out
