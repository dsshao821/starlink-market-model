"""Read-only queries behind the MCP server (weekend 4).

The server answers from the same files the site is built from, which are committed to the repo:

- site/sources/counties/county_score.csv      one row per county (score, inputs, percentiles, tier, reason)
- site/sources/counties/county_providers.csv  providers by name per county (weekend 5)
- site/sources/meta/build_info.csv            as-of dates, weights and counts for the build

A build made before the competitor layer (weekend 5) has no competition columns and no providers file.
The tools then answer with the three original inputs, and competitor_view says the layer isn't built.

So anyone who clones the repo can run the server without the raw FCC, ACS or Ookla files, and CI
checks it against the real build. The CSVs are loaded into an in-memory DuckDB database once, and
every tool runs a fixed, parameterized query. There is no free-form SQL.

Every function here returns plain dicts and lists, and raises AreaError with a message written for
the person (or model) asking when an input can't be answered.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import duckdb

from smm.paths import ROOT, config

DATA_DIR = ROOT / "site" / "sources"
METHODOLOGY_MD = ROOT / "site" / "pages" / "methodology.md"
RELEASE_CHECK = ROOT / "docs" / "freshness.json"   # written by the monthly data-check workflow

TIERS = ("Push", "Grow", "Low priority")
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
        return cls(con, info, config(), names, has_comp, has_prov)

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
        return COUNTY_COLUMNS + (COMPETITOR_COLUMNS if self.has_competition else ())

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
        raise AreaError(f"Unknown tier {_echo(tier)}. Use Push, Grow or Low priority.")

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
        if t == "Hold":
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
        elif total > n:
            out["note"] = f"Showing the top {n} of {total} by score."
        return out

    def explain_area(self, area: str) -> dict:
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
        if check := release_check():
            out["release_check"] = check
        return out

    # ---------- resources ----------

    def methodology(self) -> str:
        """The site's methodology page as plain markdown, with this build's numbers filled in."""
        text = METHODOLOGY_MD.read_text()
        text = re.sub(r"\A---.*?---\s*", "# Methodology\n\n", text, flags=re.S)
        text = re.sub(r"```sql.*?```\s*", "", text, flags=re.S)

        def value(m: re.Match) -> str:
            col, fmt = m.group(1), m.group(2)
            v = self.info.get(col, "?")
            if fmt == "usd0":
                return f"${float(v):,.0f}"
            return str(v)

        text = re.sub(r"<Value data=\{info\} column=(\w+)(?: fmt=(\w+))? */>", value, text)
        return text.strip() + f"\n\nBuild: {self.info['built_on']}, ACS {self.info['acs_vintage']}, " \
                              f"Ookla {self.info['ookla_quarter']}.\n"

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
