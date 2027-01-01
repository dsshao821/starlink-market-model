"""Read-only queries behind the MCP server (weekend 4).

The server answers from the same files the site is built from, which are committed to the repo:

- site/sources/counties/county_score.csv      one row per county (score, inputs, percentiles, tier, reason)
- site/sources/counties/county_providers.csv  providers by name per county (weekend 5)
- site/sources/counties/county_history.csv    coverage and tier by FCC release, for what_changed
- site/sources/meta/build_info.csv            as-of dates, weights and counts for the build
- site/sources/counties/hex_capacity.csv      weekend 7: hexes in the capacity states, for Hold and what_if

A build made before the competitor layer (weekend 5) has no competition columns and no providers file.
The tools then answer with the three original inputs, and competitor_view says the layer isn't built.
A build made before the capacity model (weekend 7) has no Hold tier and no hexes: what_if then varies the
weights only, and asking for Hold says why there is none.

So anyone who clones the repo can run the server without the raw FCC, ACS or Ookla files, and CI
checks it against the real build. The CSVs are loaded into an in-memory DuckDB database once, and
every tool runs a fixed, parameterized query. There is no free-form SQL.

Every function here returns plain dicts and lists, and raises AreaError with a message written for
the person (or model) asking when an input can't be answered.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import duckdb

from smm import history, hold
from smm.paths import ROOT, config

DATA_DIR = ROOT / "site" / "sources"
METHODOLOGY_MD = ROOT / "site" / "pages" / "methodology.md"
RELEASE_CHECK = ROOT / "docs" / "freshness.json"   # written by the monthly data-check workflow

TIERS = ("Push", "Grow", "Low priority")
TIER_ORDER = ("Push", "Grow", "Hold", "Low priority", "Insufficient data")
TIER_ALIASES = {"push": "Push", "grow": "Grow", "low": "Low priority", "low priority": "Low priority",
                "low-priority": "Low priority", "lowpriority": "Low priority"}
HOLD_NOTE = ("No county is Hold yet. Hold means strong demand in an area that is likely congested, and it "
             "needs the capacity model, which is a later milestone. Only Push, Grow and Low priority exist now.")

# Columns returned for one county, in the order a person reads them.
COUNTY_COLUMNS = (
    "county_fips", "county_name", "state", "tier", "score_rank", "score", "fit", "fit_pct", "score_pct",
    "p_need", "p_ability", "p_headroom", "p_market", "households", "median_hh_income", "satellite_share",
    "share_terrestrial_100_20", "market_hh", "unserved_hh", "rural_share_unserved", "median_down_mbps",
    "ookla_tests", "has_ookla", "reason",
)

# Weekend 5 columns, returned only when the build has them.
COMPETITOR_COLUMNS = (
    "p_competition", "competitive_pressure", "share_cable_100_20", "share_fiber_100_20",
    "share_fixed_wireless_100_20", "share_cable_or_fiber_100_20", "terrestrial_providers",
    "wireless_carrier_providers", "satellite_share_pre_starlink", "satellite_hh_pre_starlink",
    "satellite_pre_starlink_pct", "conversion_target",
)

INPUTS = (
    # (key, percentile column, weight column in build_info, label)
    ("need", "p_need", "w_need", "Need"),
    ("ability_to_pay", "p_ability", "w_ability", "Ability to pay"),
    ("headroom", "p_headroom", "w_headroom", "Headroom"),
)
COMPETITION_INPUT = ("competition", "p_competition", "w_competition", "Competition")
# Weekend 7 columns, returned only when the build has the capacity model.
CAPACITY_COLUMNS = (
    "capacity_modelled", "tier_v1", "hold_share", "hexes", "hold_hexes", "unserved_locations",
    "bead_terrestrial", "bead_fiber", "bead_spacex", "bead_amazon_leo", "bead_terrestrial_share", "window_closing",
)
# Added after weekend 7 (terrestrial BEAD awards at homes this FCC map lists as unserved). Older builds lack it.
BEAD_UNSERVED_COLUMN = "bead_terrestrial_unserved"
CAPACITY_PARAMS = ("ceiling_subscribers_per_cell", "take_rate_unserved", "take_rate_served", "hold_min_share")
NO_CAPACITY_MODEL = ("This build has no capacity model yet, so there is no Hold tier and no cell ceiling or take "
                     "rate to change. Rebuild with `make capacity site-data` (weekend 7) to add it.")
H3_PATTERN = re.compile(r"^[0-9a-f]{15}$")

# Census regions and divisions, for export_territory_list (Puerto Rico is in none).
DIVISIONS = {
    "New England": ("CT", "ME", "MA", "NH", "RI", "VT"),
    "Middle Atlantic": ("NJ", "NY", "PA"),
    "East North Central": ("IL", "IN", "MI", "OH", "WI"),
    "West North Central": ("IA", "KS", "MN", "MO", "NE", "ND", "SD"),
    "South Atlantic": ("DE", "DC", "FL", "GA", "MD", "NC", "SC", "VA", "WV"),
    "East South Central": ("AL", "KY", "MS", "TN"),
    "West South Central": ("AR", "LA", "OK", "TX"),
    "Mountain": ("AZ", "CO", "ID", "MT", "NV", "NM", "UT", "WY"),
    "Pacific": ("AK", "CA", "HI", "OR", "WA"),
}
REGIONS = {
    "Northeast": DIVISIONS["New England"] + DIVISIONS["Middle Atlantic"],
    "Midwest": DIVISIONS["East North Central"] + DIVISIONS["West North Central"],
    "South": DIVISIONS["South Atlantic"] + DIVISIONS["East South Central"] + DIVISIONS["West South Central"],
    "West": DIVISIONS["Mountain"] + DIVISIONS["Pacific"],
} | DIVISIONS
TERRITORY_MAX_ROWS = 500
TERRITORY_COLUMNS = ("territory_id", "territory_name", "territory_type", "state", "priority", "national_rank",
                     "score", "addressable_households", "flags", "rationale")

# what_changed: the measure a caller names -> its column in county_history.csv
MEASURES = {"fiber": "share_fiber_100_20", "fixed_wireless": "share_fixed_wireless_100_20",
            "cable": "share_cable_100_20", "terrestrial": "share_terrestrial_100_20"}
BIG_MOVE = 0.10   # a county "gained" or "lost" when its share moved by at least this (10 points)
NO_HISTORY = ("This build has only one FCC release, so there is nothing to compare. Add older ones with "
              "`make history BUILDS=<data-builds checkout>`.")
CHANGE_NOTE = ("These are changes in what providers reported to the FCC. A jump or drop can be a corrected filing "
               "rather than a network built or removed.")
DROPPED_NOTE = (f"providers_dropped: a terrestrial provider that reported at least {history.LARGE:.0%} of the county's "
                f"homes in the earlier release and under a quarter of that in the later one. Treat that county's change "
                f"as doubtful: it can be a filing change, a sale or a new company name rather than lost service. In the "
                f"2026-06-30 release Metronet filed most of its homes as business-only, which this model doesn't count.")
TIER_NOTE = ("Tiers rank counties against each other, so one can change tier while its own coverage barely moves. "
             "These are tiers before the capacity check (no Hold).")

NO_COMPETITOR_LAYER = ("This build has no competitor layer yet. Rebuild with `make competitors score site-data` "
                       "(weekend 5) to add it.")

DATA_DICTIONARY = {
    "county_fips": "5-digit county FIPS code, as text so the leading zero stays (06037 is Los Angeles).",
    "county_name": "County name and state as the Census writes it.",
    "state": "2-letter state code (DC and PR included).",
    "tier": "Push, Grow, Low priority, or Insufficient data when an input is missing. Hold is not in v1.",
    "score_rank": "Rank by score across all scored counties, 1 = highest. Ties share a rank.",
    "score": "market_hh x fit, rounded. Roughly: households worth going after, adjusted for fit.",
    "fit": "Weighted geometric mean of p_need, p_ability and p_headroom (0 to 1).",
    "fit_pct": "Percentile of fit across scored counties (0 to 1).",
    "score_pct": "Percentile of score across scored counties (0 to 1). Tiers use this and fit_pct.",
    "p_need": "Need percentile: share of locations without terrestrial 100/20 Mbps (FCC), blended 70/30 "
              "with a low median Ookla fixed download where the county has 30+ tests. Floored at 0.01.",
    "p_ability": "Ability-to-pay percentile: median household income, halved below the income floor. Floored at 0.01.",
    "p_headroom": "Headroom percentile: a low satellite subscription share (ACS B28002). Floored at 0.01.",
    "p_market": "Market-size percentile: market_hh across counties.",
    "households": "Households (ACS 5-year).",
    "median_hh_income": "Median household income in dollars (ACS B19013).",
    "satellite_share": "Share of households with a satellite internet subscription (ACS B28002); includes Viasat and HughesNet.",
    "share_terrestrial_100_20": "Share of residential locations with terrestrial (wired or fixed wireless) 100/20 Mbps (FCC).",
    "market_hh": "Households without terrestrial 100/20, with urban ones counted at the urban weight (the market size in the score).",
    "unserved_hh": "Households without terrestrial 100/20, plain count (no urban discount).",
    "rural_share_unserved": "Share of the county's unserved locations that are rural (FCC Urban/Rural rows).",
    "median_down_mbps": "Median Ookla fixed download across the county's tiles, Mbps. All providers, not Starlink.",
    "ookla_tests": "Ookla speed tests in the county's tiles that quarter.",
    "has_ookla": "True when the county has enough Ookla tests (30+) for Ookla to count toward need.",
    "reason": "One sentence on the strongest and weakest inputs, from the site export.",
}

COMPETITOR_DICTIONARY = {
    "p_competition": "Competition percentile: low competitive pressure ranks high (1 = the least contested county). "
                     "Floored at 0.01.",
    "competitive_pressure": "Cable 100/20 share + fiber 100/20 share + fixed wireless weight x fixed wireless 100/20 "
                            "share: roughly how many terrestrial 100/20 options a home has, fixed wireless counted extra.",
    "share_cable_100_20": "Share of residential locations offered cable at 100/20 Mbps (FCC).",
    "share_fiber_100_20": "Share of residential locations offered fiber at 100/20 Mbps (FCC).",
    "share_fixed_wireless_100_20": "Share of residential locations offered fixed wireless at 100/20 Mbps (FCC).",
    "share_cable_or_fiber_100_20": "Share of residential locations offered cable or fiber at 100/20 Mbps (FCC).",
    "terrestrial_providers": "Terrestrial providers covering at least the minimum share of homes, at any speed "
                             "(FCC provider summary).",
    "wireless_carrier_providers": "How many of T-Mobile, Verizon and AT&T cover at least that share (any technology).",
    "satellite_share_pre_starlink": "Share of households with satellite internet in ACS 2015-2019, before Starlink "
                                    "sold to consumers: Viasat, HughesNet and similar.",
    "satellite_hh_pre_starlink": "Households with satellite internet in ACS 2015-2019.",
    "satellite_pre_starlink_pct": "Percentile of satellite_share_pre_starlink across counties.",
    "conversion_target": "True when the pre-Starlink satellite share is high and few homes have cable or fiber at "
                         "100/20. A flag only; it is not in the score. Empty when ACS 2015-2019 has no row.",
}

CAPACITY_DICTIONARY = {
    "tier": "With the capacity model, Hold is a fourth tier, only in the capacity states (see build_info "
            "capacity_states).",
    "capacity_modelled": "True for counties in the capacity states, which have hexes and can be Hold.",
    "tier_v1": "The tier before the capacity check (Push, Grow or Low priority). Hold replaces Push or Grow.",
    "hold_share": "Share of the county's homes without terrestrial 100/20 (FCC locations) that are in hexes where "
                  "assumed Starlink demand is over the assumed cell ceiling.",
    "hexes": "H3 hexes (resolution in build_info) with homes in the county.",
    "hold_hexes": "Of those, hexes over the ceiling.",
    "unserved_locations": "Residential locations without terrestrial 100/20 Mbps in the FCC location files.",
    "bead_terrestrial": "Homes with a BEAD award for fiber, cable, fixed wireless or copper. BEAD eligibility was "
                        "set on earlier FCC maps and by default didn't count unlicensed fixed wireless as service, "
                        "so some of these homes have terrestrial 100/20 here.",
    "bead_terrestrial_unserved": "Of those, homes this FCC map lists without terrestrial 100/20 (the window-closing "
                                 "count).",
    "bead_fiber": "Fiber awards, of bead_terrestrial.",
    "bead_spacex": "Homes with a BEAD award to Starlink (low-orbit satellite).",
    "bead_amazon_leo": "Homes with a BEAD award to Amazon Leo (formerly Kuiper).",
    "bead_terrestrial_share": "bead_terrestrial_unserved / unserved_locations (0 to 1).",
    "window_closing": "True when terrestrial BEAD awards cover at least window_closing_min_share of the county's "
                      "unserved homes: sell now, expect churn when the new service arrives.",
}
HEX_DICTIONARY = {
    "h3": "H3 cell id (15 hex characters).",
    "residential / unserved / served": "Residential FCC locations in the hex (and county), split by terrestrial 100/20.",
    "lat_factor": "Starlink satellites overhead at the hex's latitude relative to the ceiling's reference latitude "
                  "(CelesTrak shell counts).",
    "demand": "unserved x take_rate_unserved + served x take_rate_served (assumed subscribers).",
    "ceiling": "ceiling_subscribers_per_cell x lat_factor x area_scale (assumed capacity).",
}

PROVIDER_KINDS = {"starlink": "Starlink", "gso_satellite": "high-orbit satellite", "other_leo": "other low-orbit satellite",
                  "terrestrial": "terrestrial"}


DC_ALIASES = {"washingtondc", "dc", "districtofcolumbia", "washingtondistrictofcolumbia"}


class AreaError(ValueError):
    """An input the model can't answer, with a message meant for whoever asked."""


def _echo(value, limit: int = 60) -> str:
    """Quote what the caller typed in an error message, cut short so a huge input isn't repeated back."""
    s = " ".join(str(value).split())
    return f"'{s[:limit]}...'" if len(s) > limit else f"'{s}'"


@dataclass
class Model:
    con: duckdb.DuckDBPyConnection
    info: dict
    cfg: dict
    state_names: dict  # "TX" -> "Texas"
    has_competition: bool = False   # the build has the weekend 5 columns
    has_providers: bool = False     # and the providers file
    has_capacity: bool = False      # the build has the weekend 7 capacity model (Hold tier and hexes)
    sensitivity: list | None = None  # weekend 8: rows of meta/sensitivity.csv, for the methodology resource
    has_bead_unserved: bool = False  # the build counts terrestrial BEAD awards at unserved homes on their own
    releases: tuple = ()  # FCC as-of dates in county_history.csv, oldest first

    # ---------- loading ----------

    @classmethod
    def load(cls, data_dir: Path | str | None = None) -> "Model":
        data_dir = Path(data_dir or os.environ.get("SMM_DATA_DIR") or DATA_DIR)
        county_csv = data_dir / "counties" / "county_score.csv"
        info_csv = data_dir / "meta" / "build_info.csv"
        for p in (county_csv, info_csv):
            if not p.exists():
                raise SystemExit(f"{p} is missing. Run `make site-data` (real data) or `make site-sample`.")
        con = duckdb.connect()
        con.execute(
            "CREATE TABLE county AS SELECT * FROM read_csv(?, header = true, "
            "types = {'county_fips': 'VARCHAR', 'state': 'VARCHAR'})",
            [str(county_csv)],
        )
        with open(info_csv, newline="") as fh:
            info = next(csv.DictReader(fh))
        names = dict(con.execute(
            "SELECT state, any_value(split_part(county_name, ', ', -1)) FROM county GROUP BY 1").fetchall())
        cols = {r[0] for r in con.execute("DESCRIBE county").fetchall()}
        has_comp = set(COMPETITOR_COLUMNS) <= cols and "w_competition" in info
        prov_csv = data_dir / "counties" / "county_providers.csv"
        has_prov = has_comp and prov_csv.exists()
        if has_prov:
            con.execute(
                "CREATE TABLE providers AS SELECT * FROM read_csv(?, header = true, "
                "types = {'county_fips': 'VARCHAR', 'provider': 'VARCHAR', 'kind': 'VARCHAR', "
                "'wireless_carrier': 'BOOLEAN', 'coverage': 'DOUBLE'})", [str(prov_csv)])
        hex_csv = data_dir / "counties" / "hex_capacity.csv"
        has_cap = (set(CAPACITY_COLUMNS) <= cols and hex_csv.exists()
                   and all(k in info for k in CAPACITY_PARAMS))
        if has_cap:
            con.execute(
                "CREATE TABLE hex_parts AS SELECT * FROM read_csv(?, header = true, "
                "types = {'h3': 'VARCHAR', 'county_fips': 'VARCHAR', 'state': 'VARCHAR'})", [str(hex_csv)])
        history_csv = data_dir / "counties" / "county_history.csv"
        releases: tuple = ()
        if history_csv.exists():
            con.execute(
                "CREATE TABLE history AS SELECT * FROM read_csv(?, header = true, "
                "types = {'release': 'VARCHAR', 'county_fips': 'VARCHAR'})", [str(history_csv)])
            releases = tuple(r[0] for r in con.execute(
                "SELECT DISTINCT release FROM history ORDER BY 1").fetchall())
        if releases:   # written together with county_history.csv (smm.history)
            con.execute(
                "CREATE TABLE provider_history AS SELECT * FROM read_csv(?, header = true, "
                "types = {'release': 'VARCHAR', 'county_fips': 'VARCHAR', 'provider': 'VARCHAR'})",
                [str(data_dir / "counties" / "county_provider_history.csv")])
        sens_csv = data_dir / "meta" / "sensitivity.csv"
        sens = None
        if sens_csv.exists():
            with open(sens_csv, newline="") as fh:
                sens = list(csv.DictReader(fh))
        hex_cols = {r[0] for r in con.execute("DESCRIBE hex_parts").fetchall()} if has_cap else set()
        has_bead_unserved = BEAD_UNSERVED_COLUMN in cols and BEAD_UNSERVED_COLUMN in hex_cols
        return cls(con, info, config(), names, has_comp, has_prov, has_cap, sens, has_bead_unserved, releases)

    # ---------- helpers ----------

    def _rows(self, sql: str, params: list) -> list[dict]:
        rel = self.con.execute(sql, params)
        cols = [d[0] for d in rel.description]
        return [dict(zip(cols, r)) for r in rel.fetchall()]

    @property
    def inputs(self) -> tuple:
        return INPUTS + ((COMPETITION_INPUT,) if self.has_competition else ())

    @property
    def county_columns(self) -> tuple:
        return (COUNTY_COLUMNS + (COMPETITOR_COLUMNS if self.has_competition else ())
                + (CAPACITY_COLUMNS if self.has_capacity else ())
                + ((BEAD_UNSERVED_COLUMN,) if self.has_bead_unserved else ()))

    def build_params(self) -> hold.Params:
        """The capacity assumptions this build was made with (from build_info)."""
        return hold.Params(*(float(self.info[k]) for k in CAPACITY_PARAMS))

    @property
    def capacity_states(self) -> list[str]:
        return self.info.get("capacity_states", "").split() if self.has_capacity else []

    def weights(self) -> dict:
        w = {k: float(self.info[wcol]) for k, _, wcol, _ in self.inputs}
        total = sum(w.values())
        return {k: v / total for k, v in w.items()}

    def tier_rules(self) -> dict:
        """The tier thresholds this build was made with (from build_info, not today's config)."""
        keys = ("push_min_score_pct", "push_min_fit_pct", "grow_min_score_pct", "grow_min_fit_pct",
                "grow_any_size_fit_pct")
        return {k: float(self.info[k]) for k in keys}

    def state_code(self, state: str | None) -> str | None:
        if state is None or not str(state).strip():
            return None
        s = str(state).strip()
        if s.upper() in self.state_names:
            return s.upper()
        for code, name in self.state_names.items():
            if name.lower() == s.lower():
                return code
        raise AreaError(f"Unknown state {_echo(state)}. Use a 2-letter code such as TX or a name such as Texas.")

    def tier_name(self, tier: str | None) -> str | None:
        if tier is None or not str(tier).strip():
            return None
        key = str(tier).strip().lower()
        if key == "hold":
            return "Hold"
        if key in TIER_ALIASES:
            return TIER_ALIASES[key]
        raise AreaError(f"Unknown tier {_echo(tier)}. Use Push, Grow, {'Hold, ' if self.has_capacity else ''}"
                        f"or Low priority.")

    def resolve(self, area: str) -> str:
        """FIPS code or a county name ('Kern County, CA', 'Kern, California', 'Kern') -> FIPS."""
        a = str(area).strip()
        if re.fullmatch(r"\d{4,5}", a):
            fips = a.zfill(5)
            if self.con.execute("SELECT 1 FROM county WHERE county_fips = ?", [fips]).fetchone():
                return fips
            raise AreaError(f"No county with FIPS {fips} in the model. FIPS codes are 5 digits, such as 06037.")
        if not a:
            raise AreaError("Give a county FIPS code (such as 06037) or a name (such as Kern County, CA).")
        if re.sub(r"[\s.,]", "", a).lower() in DC_ALIASES:      # DC's one county is "District of Columbia"
            a = "District of Columbia, DC"
        name, _, st = a.rpartition(",") if "," in a else (a, "", "")
        state = self.state_code(st) if st.strip() else None
        unit = r"\s+(county|parish|borough|census area|city and borough|municipality|municipio)$"
        base = re.sub(unit, "", name.strip(), flags=re.I)
        said_unit = base.lower() != name.strip().lower() or bool(re.search(r"\s+city$", name.strip(), flags=re.I))
        # Independent cities (Baltimore city, Richmond city, St. Louis city, ...) are separate rows from the
        # county of the same name and keep "city" in their name. If the caller didn't say county or city, both
        # are candidates, so "Baltimore, MD" asks which one instead of quietly picking the county.
        names = [base.lower()] if said_unit else [base.lower(), base.lower() + " city"]
        params = list(names)
        marks = ", ".join("?" for _ in names)
        sql = ("SELECT county_fips, county_name FROM county WHERE "
               "lower(regexp_replace(split_part(county_name, ', ', 1), "
               "'\\s+(County|Parish|Borough|Census Area|City and Borough|Municipality|Municipio)$', '')) "
               f"IN ({marks})")
        if state:
            sql += " AND state = ?"
            params.append(state)
        hits = self.con.execute(sql + " ORDER BY county_fips", params).fetchall()
        if len(hits) == 1:
            return hits[0][0]
        if not hits:
            raise AreaError(f"No county matches {_echo(area)}. Try the FIPS code or 'Name County, ST'.")
        listed = "; ".join(f"{f} {n}" for f, n in hits[:12])
        more = f" and {len(hits) - 12} more" if len(hits) > 12 else ""
        # Same-named county and city in one state (bare "Baltimore") need County or city, not a state.
        one_state = state or len({f[:2] for f, _ in hits}) == 1
        fix = ("Add 'County' or 'city' to the name, or use the FIPS code." if one_state
               else "Add the state or use the FIPS code.")
        raise AreaError(f"{_echo(area)} matches {len(hits)} counties: {listed}{more}. {fix}")

    def county(self, fips: str) -> dict:
        cols = ", ".join(self.county_columns)
        return self._rows(f"SELECT {cols} FROM county WHERE county_fips = ?", [fips])[0]

    def state_rank(self, fips: str) -> int | None:
        r = self.con.execute(
            "SELECT state_rank FROM (SELECT county_fips, rank() OVER (PARTITION BY state ORDER BY score DESC) "
            "AS state_rank FROM county WHERE score_rank IS NOT NULL) WHERE county_fips = ?", [fips]).fetchone()
        return int(r[0]) if r else None

    # ---------- tools ----------

    def top_markets(self, state: str | None = None, tier: str | None = None, n: int = 10,
                    conversion_target: bool | None = None) -> dict:
        n = int(n)
        if not 1 <= n <= 50:
            raise AreaError("n must be between 1 and 50.")
        code, t = self.state_code(state), self.tier_name(tier)
        filters = {"state": code, "tier": t, "n": n}
        if conversion_target is not None:
            if not self.has_competition:
                raise AreaError(NO_COMPETITOR_LAYER)
            filters["conversion_target"] = bool(conversion_target)
        if t == "Hold" and not self.has_capacity:
            return {"filters": filters, "total_matching": 0, "counties": [], "note": HOLD_NOTE}
        where, params = ["score_rank IS NOT NULL"], []
        if conversion_target is not None:
            # unknown (no ACS 2015-2019 row) is neither, so it matches neither filter
            where.append("conversion_target = ?")
            params.append(bool(conversion_target))
        if code:
            where.append("state = ?")
            params.append(code)
        if t:
            where.append("tier = ?")
            params.append(t)
        w = " AND ".join(where)
        total = self.con.execute(f"SELECT count(*) FROM county WHERE {w}", params).fetchone()[0]
        extra = ", conversion_target" if self.has_competition else ""
        rows = self._rows(
            f"SELECT score_rank AS national_rank, county_fips, county_name, state, tier, score, fit, "
            f"market_hh{extra}, reason FROM county WHERE {w} ORDER BY score DESC, county_fips LIMIT ?", [*params, n])
        for i, r in enumerate(rows, 1):
            r["rank_in_results"] = i
        out = {"filters": filters, "total_matching": int(total), "counties": rows}
        if total == 0:
            out["note"] = "No scored county matches these filters."
            if t == "Hold":
                out["note"] += (f" Hold is only modelled in {', '.join(self.capacity_states)}: the capacity check "
                                f"needs location-level FCC files, so it runs for a few states.")
        elif total > n:
            out["note"] = f"Showing the top {n} of {total} by score."
        return out

    def explain_area(self, area: str) -> dict:
        h = str(area).strip().lower()
        if H3_PATTERN.match(h):
            if not self.has_capacity:
                raise AreaError(f"{_echo(area)} looks like an H3 hex id. " + NO_CAPACITY_MODEL)
            return self.explain_hex(h)
        fips = self.resolve(area)
        c = self.county(fips)
        out = {"county_fips": fips, "county_name": c["county_name"], "state": c["state"], "tier": c["tier"],
               "reason": c["reason"]}
        if c["score_rank"] is None:
            out["note"] = "This county is not scored because an input is missing, so it has no rank or tier."
            return out
        w = self.weights()
        floor = float(self.info["income_floor"])
        rank_floor = float(self.info["rank_floor"])
        raw = {
            "need": {"share_without_terrestrial_100_20": _r(1 - c["share_terrestrial_100_20"], 4),
                     "median_ookla_down_mbps": c["median_down_mbps"], "ookla_tests": c["ookla_tests"],
                     "ookla_counted": bool(c["has_ookla"])},
            "ability_to_pay": {"median_hh_income": c["median_hh_income"],
                               "below_income_floor": c["median_hh_income"] < floor},
            "headroom": {"satellite_share": c["satellite_share"]},
        }
        if self.has_competition:
            raw["competition"] = {
                "competitive_pressure": c["competitive_pressure"],
                "share_cable_100_20": c["share_cable_100_20"], "share_fiber_100_20": c["share_fiber_100_20"],
                "share_fixed_wireless_100_20": c["share_fixed_wireless_100_20"],
                "terrestrial_providers": c["terrestrial_providers"]}
        inputs = [self._input_effect(c, key, pcol, label, w[key], rank_floor) | {"raw": raw[key]}
                  for key, pcol, _, label in self.inputs]
        words = {3: "three", 4: "four"}.get(len(inputs), str(len(inputs)))
        out.update({
            "national_rank": c["score_rank"], "state_rank": self.state_rank(fips), "score": c["score"],
            "how_the_score_is_made": (f"score = market size ({c['market_hh']:,} households) x fit ({c['fit']}). "
                                      f"Fit is the weighted geometric mean of the {words} inputs below; a county "
                                      f"at the median on all {words} has fit 0.5."),
            "market_size": {"market_hh": c["market_hh"], "unserved_hh_unweighted": c["unserved_hh"],
                            "rural_share_unserved": c["rural_share_unserved"], "percentile": c["p_market"],
                            "urban_weight": float(self.info["urban_weight"])},
            "fit": c["fit"], "fit_pct": c["fit_pct"], "score_pct": c["score_pct"],
            "inputs": inputs,
            "why_this_tier": _tier_why(c, floor, self.tier_rules()),
            "tier_rule": _tier_rule(c, floor, self.tier_rules()),
        })
        if self.has_competition:
            out["conversion_target"] = c["conversion_target"]
        if self.has_capacity:
            if c["tier"] == "Hold":
                v1 = dict(c, tier=c["tier_v1"])
                p = self.build_params()
                out["why_this_tier"] = (
                    f"Hold: on the v1 rules it is {c['tier_v1']} ({_tier_why(v1, floor, self.tier_rules())}), but "
                    f"{c['hold_share']:.0%} of its homes without terrestrial 100/20 are in hexes over the assumed cell "
                    f"ceiling, and a Push or Grow county with at least {p.hold_min_share:.0%} there is Hold.")
                out["tier_rule"] = {"tier": "Hold", "rule": "hold",
                                    "needs": {"tier_v1_in": list(hold.HOLD_FROM), "hold_share_min": p.hold_min_share},
                                    "county": {"tier_v1": c["tier_v1"], "hold_share": c["hold_share"]},
                                    "v1_rule": _tier_rule(v1, floor, self.tier_rules())}
            out["capacity"] = self._capacity(c)
        return out

    # ---------- what changed between FCC releases ----------

    def _release_pair(self, from_release: str | None, to_release: str | None) -> tuple[str, str]:
        if len(self.releases) < 2:
            raise AreaError(NO_HISTORY)
        a = str(from_release or self.releases[0]).strip()
        b = str(to_release or self.releases[-1]).strip()
        for r in (a, b):
            if r not in self.releases:
                raise AreaError(f"No FCC release {_echo(r)}. This build has {', '.join(self.releases)}.")
        if a >= b:
            raise AreaError(f"from_release ({a}) must be earlier than to_release ({b}).")
        return a, b

    def _dropped_providers(self, a: str, b: str) -> dict[str, list[dict]]:
        """County FIPS -> the large providers of release a that release b barely reports, largest first."""
        rows = self._rows(
            f"SELECT o.county_fips, o.provider, o.coverage AS from_coverage, coalesce(n.coverage, 0) AS to_coverage "
            f"FROM provider_history o LEFT JOIN (SELECT * FROM provider_history WHERE release = ?) n "
            f"USING (county_fips, provider) WHERE o.release = ? AND o.coverage >= {history.LARGE} "
            f"AND coalesce(n.coverage, 0) < {history.KEPT} * o.coverage ORDER BY 1, 3 DESC, 2", [b, a])
        out: dict[str, list[dict]] = {}
        for r in rows:
            out.setdefault(r.pop("county_fips"), []).append(r)
        return out

    def what_changed(self, area: str | None = None, state: str | None = None, measure: str = "fiber",
                     from_release: str | None = None, to_release: str | None = None, n: int = 10) -> dict:
        n = int(n)
        if not 1 <= n <= 50:
            raise AreaError("n must be between 1 and 50.")
        key = str(measure).strip().lower().replace(" ", "_").replace("-", "_")
        if key not in MEASURES:
            raise AreaError(f"Unknown measure {_echo(measure)}. Use {', '.join(MEASURES)}.")
        a, b = self._release_pair(from_release, to_release)
        head = {"from_release": a, "to_release": b, "releases_available": list(self.releases)}
        notes = {"note": CHANGE_NOTE, "tier_note": TIER_NOTE, "providers_dropped_note": DROPPED_NOTE}
        if area and str(area).strip():
            return head | self._county_changes(self.resolve(area), a, b) | notes

        col, code = MEASURES[key], self.state_code(state)
        # Both releases are weighted by the later one's households, so a new ACS vintage isn't read as a change.
        base = (f"(SELECT n.county_fips, n.county_name, n.households, o.tier AS old_tier, n.tier AS new_tier, "
                + ", ".join(f"o.{c} AS old_{k}, n.{c} AS new_{k}" for k, c in MEASURES.items())
                + " FROM history o JOIN history n USING (county_fips) WHERE o.release = ? AND n.release = ?"
                + (" AND o.county_fips IN (SELECT county_fips FROM county WHERE state = ?)" if code else "")
                + ")")
        params = [a, b] + ([code] if code else [])

        coverage = {}
        for k in MEASURES:
            old, new = self.con.execute(
                f"SELECT sum(old_{k} * households) / sum(households), sum(new_{k} * households) / sum(households) "
                f"FROM {base} WHERE old_{k} IS NOT NULL AND new_{k} IS NOT NULL", params).fetchone()
            coverage[k] = {"from_share": _r(old, 4), "to_share": _r(new, 4),
                           "change_points": _r(100 * (new - old), 1)}

        delta = f"(new_{key} - old_{key})"
        # shares are stored to 4 decimals; round the difference so exactly 10 points counts
        counted = self.con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE round({delta}, 4) >= {BIG_MOVE}), "
            f"count(*) FILTER (WHERE round({delta}, 4) <= -{BIG_MOVE}) FROM {base}", params).fetchone()

        def movers(sign: int) -> list[dict]:
            rows = self._rows(
                f"SELECT county_fips, county_name, old_{key} AS from_share, new_{key} AS to_share, "
                f"round(100 * {delta}, 1) AS change_points, CAST(round(abs({delta}) * households) AS BIGINT) "
                f"AS households_affected, old_tier AS from_tier, new_tier AS to_tier FROM {base} "
                f"WHERE {sign} * {delta} > 0 ORDER BY abs({delta}) * households DESC, county_fips LIMIT ?",
                [*params, n])
            return [r | {"providers_dropped": [d["provider"] for d in dropped.get(r["county_fips"], [])]}
                    for r in rows]

        dropped = self._dropped_providers(a, b)
        compared = dict(self.con.execute(f"SELECT county_fips, round({delta}, 4) FROM {base}", params).fetchall())
        flagged = [f for f in compared if f in dropped]
        names = Counter(d["provider"] for f in flagged for d in dropped[f])

        tiers = self._rows(
            f"SELECT old_tier AS from_tier, new_tier AS to_tier, count(*) AS counties FROM {base} "
            f"WHERE old_tier <> new_tier GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2", params)
        return head | {
            "state": code, "measure": key, "counties_compared": int(counted[0]),
            "coverage": coverage,
            "counties_up_10_points_or_more": int(counted[1]),
            "counties_down_10_points_or_more": int(counted[2]),
            "largest_gains": movers(1), "largest_losses": movers(-1),
            "providers_dropped": {
                "counties": len(flagged),
                "of_counties_down_10_points_or_more": sum(1 for f in flagged
                                                          if compared[f] is not None and compared[f] <= -BIG_MOVE),
                "most_counties": [{"provider": p, "counties": c}
                                  for p, c in sorted(names.items(), key=lambda x: (-x[1], x[0]))[:5]]},
            "ranked_by": "households affected: the change in share times the county's households",
            "tier_changes": {"total": sum(t["counties"] for t in tiers), "moves": tiers},
        } | notes

    def _county_changes(self, fips: str, a: str, b: str) -> dict:
        rows = self._rows("SELECT * FROM history WHERE county_fips = ? AND release BETWEEN ? AND ? "
                          "ORDER BY release", [fips, a, b])
        if len(rows) < 2 or rows[0]["release"] != a or rows[-1]["release"] != b:
            raise AreaError(f"County {fips} isn't in both release {a} and release {b}.")
        first, last = rows[0], rows[-1]
        return {
            "county_fips": fips, "county_name": last["county_name"],
            "by_release": [{"release": r["release"], "households": r["households"], "tier": r["tier"],
                            **{k: r[c] for k, c in MEASURES.items()}} for r in rows],
            "change_points": {k: (None if first[c] is None or last[c] is None
                                  else _r(100 * (last[c] - first[c]), 1)) for k, c in MEASURES.items()},
            "providers_dropped": self._dropped_providers(a, b).get(fips, []),
        }

    # ---------- weekend 7: capacity ----------

    def _assumptions(self, p: hold.Params | None = None) -> dict:
        p = p or self.build_params()
        i = self.info
        return p.as_dict() | {
            "ceiling_reference_latitude": float(i["ceiling_reference_latitude"]),
            "h3_resolution": int(i["h3_resolution"]),
            "note": ("Assumptions, not facts: Starlink's cell capacity isn't public. The ceiling is a fiber industry "
                     "group's 2024 estimate, scaled by satellites overhead (CelesTrak) and hex area. Try others with "
                     "what_if."),
        }

    def _capacity(self, c: dict) -> dict:
        if not c["capacity_modelled"]:
            return {"modelled": False,
                    "note": (f"The capacity check runs only in {', '.join(self.capacity_states)}: it needs the FCC's "
                             f"location-level files. This county can't be Hold in this build.")}
        p = self.build_params()
        hexes = hold.hexes(self.con, f"(SELECT * FROM hex_parts WHERE h3 IN (SELECT h3 FROM hex_parts "
                                     f"WHERE county_fips = '{c['county_fips']}'))", p)
        over = sorted((h for h in hexes if h["over_ceiling"]), key=lambda h: h["demand"] / h["ceiling"], reverse=True)
        return {
            "modelled": True, "tier_v1": c["tier_v1"], "hold_share": c["hold_share"],
            "hexes": c["hexes"], "hold_hexes": c["hold_hexes"], "unserved_locations": c["unserved_locations"],
            "hexes_over_ceiling": [{"h3": h["h3"], "demand": _r(h["demand"], 1), "ceiling": _r(h["ceiling"], 1),
                                    "unserved_homes": int(h["unserved"]), "served_homes": int(h["served"])}
                                   for h in over[:5]],
            "bead": {"terrestrial_awards": c["bead_terrestrial"],
                     **({"terrestrial_awards_at_unserved_homes": c[BEAD_UNSERVED_COLUMN]}
                        if self.has_bead_unserved else {}),
                     "fiber_awards": c["bead_fiber"],
                     "starlink_awards": c["bead_spacex"], "amazon_leo_awards": c["bead_amazon_leo"],
                     "terrestrial_share_of_unserved": c["bead_terrestrial_share"]},
            "window_closing": {
                "flag": c["window_closing"],
                "rule": (f"terrestrial BEAD awards (fiber, cable, fixed wireless) for at least "
                         f"{float(self.info['window_closing_min_share']):.0%} of the county's unserved homes"),
                "meaning": "Sell now, but expect churn when the BEAD-funded service is built in the next few years."},
            "assumptions": self._assumptions(p),
            "how": ("Each hex: demand = unserved homes x take rate + served homes x served take rate; ceiling = "
                    "subscribers per cell x latitude factor x area scale. hold_share = unserved homes in hexes over "
                    "the ceiling / all the county's unserved homes."),
        }

    def explain_hex(self, h: str) -> dict:
        parts = self._rows("SELECT p.*, c.county_name, c.tier_v1, c.tier FROM hex_parts p JOIN county c USING "
                           "(county_fips) WHERE h3 = ? ORDER BY residential DESC", [h])
        if not parts:
            raise AreaError(f"No hex {h} in the capacity model. It covers {', '.join(self.capacity_states)} at H3 "
                            f"resolution {self.info['h3_resolution']}.")
        p = self.build_params()
        hx = hold.hexes(self.con, f"(SELECT * FROM hex_parts WHERE h3 = '{h}')", p)[0]
        main = parts[0]
        priority = hex_priority(hx["over_ceiling"], main["tier_v1"])
        return {
            "h3": h, "state": hx["state"], "lat": hx["lat"], "lon": hx["lon"],
            "priority": priority,
            "why": (f"Assumed demand {hx['demand']:.0f} subscribers vs a ceiling of {hx['ceiling']:.0f}: "
                    + ("over the ceiling" if hx["over_ceiling"] else "under the ceiling")
                    + f". Its main county, {main['county_name']}, is {main['tier_v1']} on the v1 rules"
                    + (", so this hex is Hold." if priority == "Hold" else
                       "; only a Push or Grow area becomes Hold." if hx["over_ceiling"] else ".")),
            "homes": {"residential": int(hx["residential"]), "unserved": int(hx["unserved"]),
                      "served": int(hx["served"])},
            "demand": _r(hx["demand"], 1), "ceiling": _r(hx["ceiling"], 1), "over_ceiling": bool(hx["over_ceiling"]),
            "latitude_factor": hx["lat_factor"],
            "counties": [{"county_fips": r["county_fips"], "county_name": r["county_name"], "tier": r["tier"],
                          "residential": r["residential"], "unserved": r["unserved"],
                          "bead_terrestrial": r["bead_terrestrial"], "bead_starlink": r["bead_spacex"]}
                         for r in parts],
            "assumptions": self._assumptions(p),
        }

    def _scope(self, state: str | None, region: str | None) -> tuple[str, list[str] | None]:
        if state and region:
            raise AreaError("Give a state or a region, not both.")
        if state:
            code = self.state_code(state)
            return code, [code]
        if region:
            key = " ".join(str(region).split()).lower()
            for name, states in REGIONS.items():
                if name.lower() == key:
                    return name, list(states)
            raise AreaError(f"Unknown region {_echo(region)}. Use a Census region ({', '.join(list(REGIONS)[:4])}) "
                            f"or division ({', '.join(DIVISIONS)}).")
        return "US", None

    def _recompute(self, weights: dict, p: hold.Params | None,
                   urban_weight: float | None = None) -> dict[str, dict]:
        """Every scored county's score, rank and tier under these weights (and capacity assumptions),
        from the published percentiles: the same formulas as sql/score_v1.sql and smm.hold.

        urban_weight (weekend 8, for smm.sensitivity) rescales each county's market size as if urban unserved
        homes counted at that weight instead of the build's, using the county's rural share of unserved homes."""
        floor, t = float(self.info["rank_floor"]), self.tier_rules()
        total = sum(weights.values())
        terms = " + ".join(f"{float(weights[k])!r} * ln(greatest({pcol}, {floor!r}))"
                           for k, pcol, _, _ in self.inputs)
        market = "market_hh"
        if urban_weight is not None and float(urban_weight) != float(self.info["urban_weight"]):
            uw, uw0 = float(urban_weight), float(self.info["urban_weight"])
            if not 0 <= uw <= 1:
                raise AreaError("The urban weight must be between 0 and 1.")
            market = (f"market_hh * coalesce((rural_share_unserved + {uw!r} * (1 - rural_share_unserved))"
                      f" / nullif(rural_share_unserved + {uw0!r} * (1 - rural_share_unserved), 0), 1)")
        rows = self._rows(f"""
            WITH f AS (SELECT county_fips, county_name, state, {market} AS market_hh, median_hh_income,
                              exp(({terms}) / {float(total)!r}) AS fit
                       FROM county WHERE score_rank IS NOT NULL),
            s AS (SELECT *, market_hh * fit AS score, percent_rank() OVER (ORDER BY fit) AS fit_pct,
                         percent_rank() OVER (ORDER BY market_hh * fit) AS score_pct FROM f)
            SELECT county_fips, county_name, state, round(score) AS score, fit, rank() OVER (ORDER BY score DESC) AS rank,
                   CASE WHEN median_hh_income < ? THEN 'Low priority'
                        WHEN score_pct >= ? AND fit_pct >= ? THEN 'Push'
                        WHEN score_pct >= ? AND fit_pct >= ? THEN 'Grow'
                        WHEN fit_pct >= ? THEN 'Grow'
                        ELSE 'Low priority' END AS tier
            FROM s""", [float(self.info["income_floor"]), t["push_min_score_pct"], t["push_min_fit_pct"],
                        t["grow_min_score_pct"], t["grow_min_fit_pct"], t["grow_any_size_fit_pct"]])
        out = {r["county_fips"]: r for r in rows}
        if p is not None:
            for fips, c in hold.counties(self.con, "hex_parts", p).items():
                if fips in out:
                    out[fips]["hold_share"] = c["hold_share"]
                    out[fips]["tier"] = hold.tier(out[fips]["tier"], c["hold_share"], p)
        return out

    def what_if(self, weights: dict | None = None, ceiling_subscribers_per_cell: float | None = None,
                take_rate_unserved: float | None = None, take_rate_served: float | None = None,
                hold_min_share: float | None = None, state: str | None = None, n: int = 10) -> dict:
        n = int(n)
        if not 1 <= n <= 50:
            raise AreaError("n must be between 1 and 50.")
        scope, states = self._scope(state, None)
        build_w = {k: float(self.info[wcol]) for k, _, wcol, _ in self.inputs}
        new_w = dict(build_w)
        for k, v in (weights or {}).items():
            key = str(k).strip().lower().replace(" ", "_")
            key = {"ability": "ability_to_pay", "pay": "ability_to_pay"}.get(key, key)
            if key not in build_w:
                raise AreaError(f"Unknown weight {_echo(k)}. This build's weights are {', '.join(build_w)}.")
            try:
                val = float(v)
            except (TypeError, ValueError):
                raise AreaError(f"The {key} weight must be a number, not {_echo(v)}.") from None
            if not math.isfinite(val) or val < 0:
                raise AreaError(f"The {key} weight must be zero or more.")
            new_w[key] = val
        if sum(new_w.values()) <= 0:
            raise AreaError("At least one weight must be more than zero.")
        cap_changes = {k: v for k, v in (("ceiling_subscribers_per_cell", ceiling_subscribers_per_cell),
                                        ("take_rate_unserved", take_rate_unserved),
                                        ("take_rate_served", take_rate_served),
                                        ("hold_min_share", hold_min_share)) if v is not None}
        if cap_changes and not self.has_capacity:
            raise AreaError(NO_CAPACITY_MODEL)
        base_p = self.build_params() if self.has_capacity else None
        new_p = None
        if base_p is not None:
            try:
                new_p = base_p.with_(**cap_changes).check()
            except (TypeError, ValueError) as e:
                raise AreaError(str(e)) from None
        base, new = self._recompute(build_w, base_p), self._recompute(new_w, new_p)
        published = dict(self.con.execute("SELECT county_fips, tier FROM county WHERE score_rank IS NOT NULL").fetchall())
        in_scope = [f for f in base if states is None or base[f]["state"] in states]

        def counts(table: dict) -> dict:
            out = {t: 0 for t in TIER_ORDER if t != "Insufficient data" and (t != "Hold" or self.has_capacity)}
            for f in in_scope:
                out[table[f]["tier"]] = out.get(table[f]["tier"], 0) + 1
            return out

        changed = sorted((f for f in in_scope if base[f]["tier"] != new[f]["tier"]),
                         key=lambda f: (-new[f]["score"], f))
        top = sorted(in_scope, key=lambda f: (new[f]["rank"], f))[:n]
        w_changes = {k: {"build": build_w[k], "scenario": new_w[k]} for k in build_w if new_w[k] != build_w[k]}
        out = {
            "scope": scope,
            "changes": {"weights": w_changes,
                        "capacity": {k: {"build": getattr(base_p, k), "scenario": getattr(new_p, k)}
                                     for k in cap_changes}},
            "scenario": {"weights": new_w,
                         "weights_as_shares": {k: round(v / sum(new_w.values()), 3) for k, v in new_w.items()},
                         "capacity": new_p.as_dict() if new_p else None},
            "tier_counts": {"build": counts(base), "scenario": counts(new)},
            "changed_tier": {
                "count": len(changed),
                "counties": [{"county_fips": f, "county_name": new[f]["county_name"], "state": new[f]["state"],
                              "from": base[f]["tier"], "to": new[f]["tier"], "rank_build": base[f]["rank"],
                              "rank_scenario": new[f]["rank"]} for f in changed[:n]]},
            "top_counties": [{"county_fips": f, "county_name": new[f]["county_name"], "state": new[f]["state"],
                              "rank_scenario": new[f]["rank"], "rank_build": base[f]["rank"],
                              "score_scenario": new[f]["score"], "tier_scenario": new[f]["tier"],
                              "tier_build": base[f]["tier"]} for f in top],
            "notes": ["Ranks are national. Weights are relative: what counts is each one's share of the total."],
        }
        if len(changed) > n:
            out["notes"].append(f"Showing {n} of the {len(changed)} counties that change tier, highest score first.")
        if not w_changes and not cap_changes:
            out["notes"].append("Nothing was changed, so the scenario is the build.")
        if self.has_capacity:
            out["notes"].append(f"Hold is modelled only in {', '.join(self.capacity_states)}. The cell ceiling and "
                                "take rates are assumptions; Starlink's real cell capacity isn't public.")
        drift = sum(1 for f in base if base[f]["tier"] != published.get(f))
        if drift:
            out["notes"].append(f"The build column is recomputed from the published, rounded percentiles; "
                                f"{drift} {'county sits' if drift == 1 else 'counties sit'} so close to a cutoff that "
                                f"its recomputed tier differs from the published one.")
        return out

    def territory_rows(self, state: str | None = None, region: str | None = None, tier: str | None = None,
                       level: str = "county", max_rows: int | None = TERRITORY_MAX_ROWS) -> tuple[dict, list[dict]]:
        scope, states = self._scope(state, region)
        if states is None:
            raise AreaError("Give a state (WA) or a Census region or division (West, Pacific) to export. "
                            "The whole US is too long for one answer; `make territory-list` writes any scope to a file.")
        t = self.tier_name(tier)
        if t == "Hold" and not self.has_capacity:
            raise AreaError(HOLD_NOTE)
        level = str(level or "county").strip().lower()
        if level not in ("county", "hex"):
            raise AreaError("level must be county or hex.")
        filters = {"scope": scope, "tier": t, "level": level}
        if level == "county":
            where, params = [f"state IN ({', '.join('?' for _ in states)})", "score_rank IS NOT NULL"], list(states)
            if t:
                where.append("tier = ?")
                params.append(t)
            extra = (", conversion_target" if self.has_competition else "") + (", window_closing" if self.has_capacity else "")
            rows = self._rows(f"SELECT county_fips, county_name, state, tier, score_rank, score, unserved_hh, reason"
                              f"{extra} FROM county WHERE {' AND '.join(where)} ORDER BY score DESC, county_fips", params)
            out = [{"territory_id": r["county_fips"], "territory_name": r["county_name"], "territory_type": "county",
                    "state": r["state"], "priority": r["tier"], "national_rank": r["score_rank"], "score": r["score"],
                    "addressable_households": r["unserved_hh"],
                    "flags": "; ".join(f for f, on in (("conversion target", r.get("conversion_target") is True),
                                                       ("window closing", r.get("window_closing") is True)) if on),
                    "rationale": r["reason"]} for r in rows]
        else:
            if not self.has_capacity:
                raise AreaError(NO_CAPACITY_MODEL)
            outside = [s for s in states if s not in self.capacity_states]
            if outside:
                raise AreaError(f"Hex territories exist only in {', '.join(self.capacity_states)}; "
                                f"{', '.join(outside[:8])} {'has' if len(outside) == 1 else 'have'} none. "
                                f"Use level county there.")
            out = self._hex_territories(states, t)
        filters["rows"] = len(out)
        if max_rows is not None and len(out) > max_rows:
            raise AreaError(f"That is {len(out)} territories, more than {max_rows} in one answer. Narrow it with a "
                            f"tier or a state, or run `make territory-list` to write it to a file.")
        return filters, out

    def _hex_territories(self, states: list[str], tier: str | None) -> list[dict]:
        p = self.build_params()
        marks = ", ".join(f"'{s}'" for s in states)          # codes come from _scope, so they are known states
        hexes = {h["h3"]: h for h in hold.hexes(self.con, f"(SELECT * FROM hex_parts WHERE state IN ({marks}))", p)}
        # awards at homes this FCC map lists as unserved; an older build without that count caps each row at its
        # unserved homes, so the share still can't pass 100%
        bead_col = BEAD_UNSERVED_COLUMN if self.has_bead_unserved else "least(bead_terrestrial, unserved)"
        main = self._rows(f"""SELECT h3, arg_max(county_fips, residential) AS county_fips,
                                     sum({bead_col}) AS bead_terrestrial
                              FROM hex_parts WHERE state IN ({marks}) GROUP BY h3""", [])
        counties = {r["county_fips"]: r for r in self._rows(
            "SELECT county_fips, county_name, tier_v1, score_rank FROM county WHERE capacity_modelled", [])}
        min_window = float(self.info["window_closing_min_share"])
        out = []
        for m in main:
            h, c = hexes[m["h3"]], counties.get(m["county_fips"])
            if c is None or c["tier_v1"] in (None, "Insufficient data"):
                continue
            pr = hex_priority(h["over_ceiling"], c["tier_v1"])
            if tier and pr != tier:
                continue
            closing = h["unserved"] > 0 and m["bead_terrestrial"] / h["unserved"] >= min_window
            out.append({
                "territory_id": m["h3"], "territory_name": f"{c['county_name']} hex {m['h3']}",
                "territory_type": f"h3_res{self.info['h3_resolution']}", "state": h["state"], "priority": pr,
                "national_rank": c["score_rank"], "score": None, "addressable_households": int(h["unserved"]),
                "flags": "window closing" if closing else "",
                "rationale": (f"{int(h['unserved']):,} homes without terrestrial 100/20. Assumed demand "
                              f"{h['demand']:.0f} vs ceiling {h['ceiling']:.0f} subscribers ("
                              f"{'over' if h['over_ceiling'] else 'under'}). {c['county_name']} is {c['tier_v1']} on "
                              f"the v1 rules."),
                "_sort": h["unserved"],
            })
        out.sort(key=lambda r: (-r["_sort"], r["territory_id"]))
        for r in out:
            del r["_sort"]
        return out

    def export_territory_list(self, state: str | None = None, region: str | None = None, tier: str | None = None,
                              level: str = "county") -> dict:
        filters, rows = self.territory_rows(state, region, tier, level)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=TERRITORY_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        name = "_".join(x for x in ("territories", filters["scope"], filters["tier"] or "all", filters["level"]) if x)
        out = {"filters": filters, "rows": len(rows), "columns": list(TERRITORY_COLUMNS),
               "filename": re.sub(r"[^A-Za-z0-9_]+", "_", name).lower() + ".csv", "csv": buf.getvalue(),
               "note": ("Shaped like a CRM territory import: one row per territory, ranked by score (hexes by "
                        "unserved homes). addressable_households = households without terrestrial 100/20. Ookla-"
                        "derived scores: CC BY-NC-SA 4.0, noncommercial use only.")}
        if not rows:
            out["note"] = "No territory matches these filters. " + out["note"]
        return out

    def _input_effect(self, c: dict, key: str, pcol: str, label: str, weight: float, rank_floor: float) -> dict:
        p = max(float(c[pcol]), rank_floor)
        effect = (p / 0.5) ** weight          # fit relative to a county at the median on this input
        return {
            "input": label, "percentile": c[pcol], "weight": round(weight, 3), "effect_on_fit": _r(effect, 3),
            "effect": f"{'raised' if effect >= 1 else 'lowered'} fit by {abs(effect - 1) * 100:.0f}% "
                      f"versus a county at the median on {label.lower()}",
        }

    def compare_areas(self, areas: list[str]) -> dict:
        if not isinstance(areas, list) or not 2 <= len(areas) <= 5:
            raise AreaError("Give between 2 and 5 counties to compare.")
        fips = [self.resolve(a) for a in areas]
        if len(set(fips)) != len(fips):
            raise AreaError("The same county is listed twice.")
        rows = []
        for f in fips:
            c = self.county(f)
            keys = ("county_fips", "county_name", "state", "tier", "score_rank", "score", "fit", "market_hh",
                    "p_need", "p_ability", "p_headroom", "p_market", "median_hh_income", "share_terrestrial_100_20",
                    "satellite_share", "median_down_mbps")
            if self.has_competition:
                keys += ("p_competition", "competitive_pressure", "share_fixed_wireless_100_20",
                         "terrestrial_providers", "conversion_target")
            rows.append({k: c[k] for k in (*keys, "reason")})
        scored = [r for r in rows if r["score_rank"] is not None]
        out = {"counties": rows}
        if scored:
            best = max(scored, key=lambda r: r["score"])
            out["highest_score"] = {"county_fips": best["county_fips"], "county_name": best["county_name"]}
            out["strongest_by_input"] = {
                label: max(scored, key=lambda r: r[pcol])["county_fips"] for _, pcol, _, label in self.inputs}
        return out

    def competitor_view(self, area: str) -> dict:
        """Who else sells in a county, how much 100/20 competition there is, and the conversion-target flag."""
        if not self.has_competition:
            raise AreaError(NO_COMPETITOR_LAYER)
        fips = self.resolve(area)
        c = self.county(fips)
        info = self.info
        min_cov = float(info["provider_min_coverage"])
        fw_w = float(info["fixed_wireless_weight"])
        out = {"county_fips": fips, "county_name": c["county_name"], "state": c["state"], "tier": c["tier"],
               "national_rank": c["score_rank"]}
        out["technologies_at_100_20"] = {
            "cable": c["share_cable_100_20"], "fiber": c["share_fiber_100_20"],
            "fixed_wireless": c["share_fixed_wireless_100_20"], "cable_or_fiber": c["share_cable_or_fiber_100_20"],
            "any_terrestrial": c["share_terrestrial_100_20"],
            "note": "Shares of residential locations offered 100/20 Mbps by each technology (FCC).",
        }
        pressure = {
            "value": c["competitive_pressure"],
            "how": (f"cable share + fiber share + {fw_w:g} x fixed wireless share, each at 100/20: roughly how many "
                    f"terrestrial 100/20 options a home has, with fixed wireless counted extra"),
        }
        if c["score_rank"] is not None:
            w = self.weights()
            pressure |= self._input_effect(c, "competition", "p_competition", "Competition", w["competition"],
                                           float(info["rank_floor"]))
            pressure["percentile_note"] = "Percentile of low pressure: 1 is the least contested county."
        out["competitive_pressure"] = pressure

        provs = {"terrestrial_count": c["terrestrial_providers"], "min_coverage": min_cov,
                 "count_note": (f"Terrestrial providers covering at least {min_cov:.0%} of homes, at any technology "
                                f"and speed. The FCC provider summary has no speed or technology split by provider.")}
        if self.has_providers:
            rows = self._rows("SELECT provider, kind, wireless_carrier, coverage FROM providers WHERE county_fips = ? "
                              "ORDER BY kind = 'terrestrial' DESC, coverage DESC, provider", [fips])
            terr = [r for r in rows if r["kind"] == "terrestrial"]
            provs["terrestrial"] = [{"provider": r["provider"], "share_of_homes": r["coverage"],
                                     "wireless_carrier": bool(r["wireless_carrier"])} for r in terr]
            provs["wireless_carriers"] = [r["provider"] for r in terr if r["wireless_carrier"] and r["coverage"] >= min_cov]
            provs["satellite"] = [{"provider": r["provider"], "kind": PROVIDER_KINDS.get(r["kind"], r["kind"]),
                                   "share_of_homes": r["coverage"]} for r in rows if r["kind"] != "terrestrial"]
            provs["list_note"] = (f"The largest terrestrial providers (up to "
                                  f"{self.cfg['competition']['providers_per_county']}) and every satellite one.")
        out["providers"] = provs
        out["conversion_target"] = self._conversion(c)
        out["caveats"] = [
            "Availability is what providers file with the FCC, not what homes buy.",
            "Satellite shares from the ACS include every satellite provider; before 2020 that was Viasat and "
            "HughesNet, and since then it includes Starlink.",
        ]
        return out

    def _conversion(self, c: dict) -> dict:
        i = self.info
        min_pct, max_wired = float(i["conversion_min_satellite_pct"]), float(i["conversion_max_wired_share"])
        flag, pre, pct = c["conversion_target"], c["satellite_share_pre_starlink"], c["satellite_pre_starlink_pct"]
        wired = c["share_cable_or_fiber_100_20"]
        out = {"flag": flag, "satellite_share_2015_2019": pre, "satellite_households_2015_2019": c["satellite_hh_pre_starlink"],
               "satellite_share_percentile": pct, "satellite_share_now": c["satellite_share"],
               "cable_or_fiber_100_20": wired,
               "rule": (f"pre-Starlink satellite share in the {_top(min_pct)} of counties and cable or fiber 100/20 "
                        f"for under {max_wired:.0%} of homes. A flag only; it is not in the score.")}
        if flag is None:
            out["why"] = (f"Unknown: ACS {i.get('pre_starlink_acs', '2015-2019')} has no row for this county, "
                          "so its satellite share before Starlink isn't known.")
        elif flag:
            out["why"] = (f"{pre:.1%} of households had satellite internet in 2015-2019, before Starlink sold to "
                          f"consumers ({standing_words(pct)} of counties), and only {wired:.0%} of homes can get "
                          f"cable or fiber at 100/20.")
        else:
            misses = []
            if pct < min_pct:
                misses.append(f"its 2015-2019 satellite share ({pre:.1%}) is not in the {_top(min_pct)}")
            if wired >= max_wired:
                misses.append(f"{wired:.0%} of homes can get cable or fiber at 100/20")
            out["why"] = "Not a conversion target: " + " and ".join(misses) + "."
        return out

    def data_freshness(self, today: dt.date | None = None) -> dict:
        i = self.info
        built = dt.date.fromisoformat(i["built_on"])
        today = today or dt.date.today()
        q = self.con.execute(
            "SELECT count(*), count(share_terrestrial_100_20), count(median_hh_income), "
            "count(*) FILTER (WHERE has_ookla), coalesce(sum(ookla_tests), 0) FROM county").fetchone()
        fcc_as_of = i.get("fcc_as_of") or self.cfg.get("fcc", {}).get("as_of")
        out = {
            "built_on": i["built_on"], "days_since_build": (today - built).days,
            "counties": int(q[0]), "scored": int(i["scored"]),
            "tiers": {"Push": int(i["push"]), "Grow": int(i["grow"]), "Low priority": int(i["low_priority"]),
                      "Insufficient data": int(i["insufficient"])},
            "sources": [
                {"source": "FCC National Broadband Map (county summaries)",
                 "as_of": fcc_as_of or "not recorded in this build",
                 "counties_with_data": int(q[1]), "cadence": "twice a year (June 30, December 31)"},
                {"source": "Census ACS 5-year", "as_of": i["acs_vintage"], "counties_with_data": int(q[2]),
                 "cadence": "yearly; 2021-2025 expected January 2027"},
                {"source": "Ookla open data, fixed tiles", "as_of": i["ookla_quarter"],
                 "counties_with_enough_tests": int(q[3]), "speed_tests": int(q[4]), "cadence": "quarterly"},
            ],
            "license": ("Scores use Ookla data, so they are shared under CC BY-NC-SA 4.0 for noncommercial "
                        "use only (see DATA_LICENSE.md)."),
            "weights": {k: float(i[c]) for k, c in (("need", "w_need"), ("ability_to_pay", "w_ability"),
                                                     ("headroom", "w_headroom"), ("urban_weight", "urban_weight"))},
        }
        if self.has_competition:
            n_pre = self.con.execute("SELECT count(satellite_share_pre_starlink) FROM county").fetchone()[0]
            out["sources"][0]["source"] = "FCC National Broadband Map (county summaries and provider summary)"
            out["sources"].append({"source": "Census ACS 5-year, before Starlink (satellite share)",
                                   "as_of": i["pre_starlink_acs"], "counties_with_data": int(n_pre),
                                   "cadence": "fixed: chosen to end before Starlink's October 2020 public beta"})
            out["weights"]["competition"] = float(i["w_competition"])
            out["conversion_targets"] = int(i["conversion_targets"])
        if self.has_capacity:
            out["tiers"] = {t: out["tiers"][t] for t in ("Push", "Grow")} | {"Hold": int(i["hold"])} | \
                {t: out["tiers"][t] for t in ("Low priority", "Insufficient data")}
            n_hex = self.con.execute("SELECT count(DISTINCT h3) FROM hex_parts").fetchone()[0]
            out["sources"] += [
                {"source": "FCC National Broadband Map (location files, capacity states only)", "as_of": fcc_as_of,
                 "states": self.capacity_states, "hexes": int(n_hex)},
                {"source": "CelesTrak Starlink orbital elements (shell counts for the latitude factor)",
                 "as_of": i["celestrak_snapshot"], "cadence": "daily snapshot on branch celestrak-snapshots"},
                {"source": "BEAD final-proposal awards (BroadbandExpanded compilation of state final proposals)",
                 "as_of": "not recorded in this build",
                 "award_locations": int(float(i["bead_award_locations"])),
                 "found_in_fcc_files": int(float(i["bead_matched_locations"]))},
            ]
            out["capacity_assumptions"] = self._assumptions()
        if check := release_check():
            out["release_check"] = check
        return out

    # ---------- resources ----------

    def methodology(self) -> str:
        """The site's methodology page as plain markdown, with this build's numbers filled in."""
        text = METHODOLOGY_MD.read_text()
        text = re.sub(r"\A---.*?---\s*", "# Methodology\n\n", text, flags=re.S)
        text = re.sub(r"```sql.*?```\s*", "", text, flags=re.S)

        sources = {"info": self.info, "robust": self._robustness()}

        def value(m: re.Match) -> str:
            data, col, fmt = m.group(1), m.group(2), m.group(3)
            v = sources.get(data, {}).get(col)
            if v is None or v == "":
                return "?"
            if fmt == "usd0":
                return f"${float(v):,.0f}"
            if fmt in ("pct0", "pct1"):
                return f"{float(v):.{fmt[-1]}%}"
            return str(v)

        text = re.sub(r"<Value data=\{(\w+)\} column=(\w+)(?: fmt=(\w+))? */>", value, text)
        text = re.sub(r"<DataTable data=\{sensitivity\}.*?</DataTable>", self._sensitivity_table(), text, flags=re.S)
        return text.strip() + f"\n\nBuild: {self.info['built_on']}, ACS {self.info['acs_vintage']}, " \
                              f"Ookla {self.info['ookla_quarter']}.\n"

    def _robustness(self) -> dict:
        """The summary the methodology page computes from meta.sensitivity (weekend 8)."""
        rows = self.sensitivity or []
        single = [r for r in rows if r["group"] != "All at once"]
        joint = [r for r in rows if r["group"] == "All at once"]
        weights = [r for r in rows if r["group"] in ("Fit weight", "Market size")]
        capacity = [r for r in rows if r["group"] == "Capacity assumption"]
        return {
            "single_min_kept": min((int(r["top_kept"]) for r in single), default=None),
            "joint_min_kept": max((int(r["top_kept_min"]) for r in joint), default=None),
            "max_tier_change_share": max((float(r["tier_change_share"]) for r in weights), default=None),
            "hold_min": min((int(r["hold"]) for r in capacity), default=None),
            "hold_max": max((int(r["hold"]) for r in capacity), default=None),
        }

    def _sensitivity_table(self) -> str:
        if not self.sensitivity:
            return "(The sensitivity table isn't in this build: run `make sensitivity`.)"
        out = ["| Input | Change | New value | Top 25 kept | Dropped out | Counties changing tier | Push | Grow | Hold |",
               "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in self.sensitivity:
            out.append(f"| {r['input']} | {r['change']} | {r['scenario_value']} | {r['top_kept']} | "
                       f"{r['top_dropped'] or '-'} | {r['tier_changes']} | {r['push']} | {r['grow']} | {r['hold']} |")
        return "\n".join(out)

    def data_dictionary(self) -> str:
        lines = ["# Data dictionary", "",
                 "Columns of the county table the tools read (site/sources/counties/county_score.csv). "
                 "Percentiles run from 0 (lowest county) to 1 (highest).", "",
                 "| Column | Meaning |", "| --- | --- |"]
        lines += [f"| `{k}` | {v} |" for k, v in DATA_DICTIONARY.items()]
        if self.has_competition:
            lines += [f"| `{k}` | {v} |" for k, v in COMPETITOR_DICTIONARY.items()]
            lines += ["", "competitor_view also reads site/sources/counties/county_providers.csv: provider, kind "
                          "(terrestrial, starlink, gso_satellite, other_leo), wireless_carrier (T-Mobile, Verizon or "
                          "AT&T) and coverage (share of the county's homes the provider covers, any speed)."]
        if self.has_capacity:
            lines += [f"| `{k}` | {v} |" for k, v in CAPACITY_DICTIONARY.items()]
            lines += ["", "The capacity model also reads site/sources/counties/hex_capacity.csv, one row per (hex, county) "
                          "in the capacity states:", "", "| Column | Meaning |", "| --- | --- |"]
            lines += [f"| `{k}` | {v} |" for k, v in HEX_DICTIONARY.items()]
        return "\n".join(lines) + "\n"


def release_check(path: Path = RELEASE_CHECK) -> dict | None:
    """The last monthly check for newer source releases (docs/freshness.json), if there is one."""
    try:
        r = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if r.get("status") == "pending":
        return {"checked_on": None, "status": "not run yet"}
    words = {"current": "on the newest release", "update_available": "a newer release is out",
             "not_checked": "not checked", "error": "check failed"}
    return {
        "checked_on": r.get("checked_on"),
        "status": {"current": "build is on the newest releases", "update_available": "a newer release is out",
                   "error": "a check failed"}.get(r.get("status"), r.get("status")),
        "sources": [{"source": s.get("name"), "in_build": s.get("in_build"), "newest": s.get("latest"),
                     "state": words.get(s.get("state"), s.get("state"))} for s in r.get("sources", [])],
    }


def hex_priority(over_ceiling: bool, tier_v1: str | None) -> str | None:
    """A hex's priority: Hold when over the ceiling in a Push or Grow county, else the county's v1 tier."""
    return "Hold" if over_ceiling and tier_v1 in hold.HOLD_FROM else tier_v1


def _r(v, digits):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), digits)


def standing_words(p: float) -> str:
    """0.92 -> 'top 8%'; 0.3 -> 'bottom 30%'."""
    return f"top {max(1, round((1 - p) * 100))}%" if p >= 0.5 else f"bottom {max(1, round(p * 100))}%"


def _top(p: float) -> str:
    """0.75 -> 'top 25%'."""
    return f"top {round((1 - p) * 100):g}%"


def _out_of_bottom(p: float) -> str:
    """0.25 -> 'out of the bottom 25%'."""
    return f"out of the bottom {round(p * 100):g}%"


def _tier_why(c: dict, floor: float, t: dict) -> str:
    sp, fp = c["score_pct"], c["fit_pct"]
    pos = f"score percentile {sp:.2f}, fit percentile {fp:.2f}"
    push = f"Push needs a score in the {_top(t['push_min_score_pct'])} and a fit in the {_top(t['push_min_fit_pct'])}"
    if c["median_hh_income"] < floor:
        return f"Low priority because median income (${c['median_hh_income']:,}) is under ${floor:,.0f}."
    if c["tier"] == "Push":
        return (f"Push: score in the {_top(t['push_min_score_pct'])} (>= {t['push_min_score_pct']}) and fit in the "
                f"{_top(t['push_min_fit_pct'])} (>= {t['push_min_fit_pct']}); {pos}.")
    if c["tier"] == "Grow":
        if sp >= t["grow_min_score_pct"] and fp >= t["grow_min_fit_pct"]:
            return (f"Grow: score in the {_top(t['grow_min_score_pct'])} and fit {_out_of_bottom(t['grow_min_fit_pct'])} "
                    f"({push}); {pos}.")
        return (f"Grow: fit in the {_top(t['grow_any_size_fit_pct'])} (>= {t['grow_any_size_fit_pct']}) at a smaller "
                f"market size; {pos}.")
    return f"Low priority: {_closest_miss(sp, fp, t)}; {pos}."


def _closest_miss(sp: float, fp: float, t: dict) -> str:
    """Name the rule the county came closest to and the percentile that kept it out."""
    rules = [
        ("Push", f"a score in the {_top(t['push_min_score_pct'])} and a fit in the {_top(t['push_min_fit_pct'])}",
         [("score", sp, t["push_min_score_pct"]), ("fit", fp, t["push_min_fit_pct"])]),
        ("Grow", f"a score in the {_top(t['grow_min_score_pct'])} and a fit "
                 f"{_out_of_bottom(t['grow_min_fit_pct'])}",
         [("score", sp, t["grow_min_score_pct"]), ("fit", fp, t["grow_min_fit_pct"])]),
        ("Grow at any size", f"a fit in the {_top(t['grow_any_size_fit_pct'])}",
         [("fit", fp, t["grow_any_size_fit_pct"])]),
    ]
    name, needs, checks = min(rules, key=lambda r: sum(max(cut - v, 0) for _, v, cut in r[2]))
    short = [f"{what} percentile {v:.2f} is under {cut:g}" for what, v, cut in checks if v < cut]
    # A county shown on the cutoff was just under it before rounding (tier_rule carries a note).
    gap = " and ".join(short) or "it sits just under the cutoff before rounding"
    return f"closest to {name}, which needs {needs}, but {gap}"


def _tier_rule(c: dict, floor: float, t: dict) -> dict:
    """The rule that decided the tier, as numbers a client can quote, next to the county's own values."""
    out = _tier_rule_core(c, floor, t)
    # Percentiles are published to 3 decimals but tiers were decided on the unrounded values.
    cuts = [v for k, v in t.items()]
    if any(abs(c[col] - cut) < 0.0005 + 1e-9 for col in ("score_pct", "fit_pct") for cut in cuts):
        out["note"] = ("This county sits on a cutoff. Percentiles are rounded to 3 decimals here, so a value "
                       "shown equal to the cutoff may be just under it.")
    return out


def _tier_rule_core(c: dict, floor: float, t: dict) -> dict:
    sp, fp = c["score_pct"], c["fit_pct"]
    county = {"score_pct": sp, "fit_pct": fp, "median_hh_income": c["median_hh_income"]}
    if c["median_hh_income"] < floor:
        return {"tier": c["tier"], "rule": "income_floor", "needs": {"median_hh_income_min": floor}, "county": county}
    if c["tier"] == "Push":
        return {"tier": "Push", "rule": "push",
                "needs": {"score_pct_min": t["push_min_score_pct"], "fit_pct_min": t["push_min_fit_pct"]},
                "county": county}
    if c["tier"] == "Grow":
        if sp >= t["grow_min_score_pct"] and fp >= t["grow_min_fit_pct"]:
            return {"tier": "Grow", "rule": "grow_by_size",
                    "needs": {"score_pct_min": t["grow_min_score_pct"], "fit_pct_min": t["grow_min_fit_pct"]},
                    "county": county}
        return {"tier": "Grow", "rule": "grow_any_size", "needs": {"fit_pct_min": t["grow_any_size_fit_pct"]},
                "county": county}
    return {"tier": c["tier"], "rule": "none_met",
            "needs": {"push": {"score_pct_min": t["push_min_score_pct"], "fit_pct_min": t["push_min_fit_pct"]},
                      "grow_by_size": {"score_pct_min": t["grow_min_score_pct"], "fit_pct_min": t["grow_min_fit_pct"]},
                      "grow_any_size": {"fit_pct_min": t["grow_any_size_fit_pct"]}},
            "county": county}
