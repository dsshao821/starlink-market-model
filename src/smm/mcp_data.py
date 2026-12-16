"""Read-only queries behind the MCP server (weekend 4).

The server answers from the same files the site is built from, which are committed to the repo:

- site/sources/counties/county_score.csv   one row per county (score, inputs, percentiles, tier, reason)
- site/sources/meta/build_info.csv          as-of dates, weights and counts for the build

So anyone who clones the repo can run the server without the raw FCC, ACS or Ookla files, and CI
checks it against the real build. The CSVs are loaded into an in-memory DuckDB database once, and
every tool runs a fixed, parameterized query. There is no free-form SQL.

Every function here returns plain dicts and lists, and raises AreaError with a message written for
the person (or model) asking when an input can't be answered.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import duckdb

from smm.paths import ROOT, config

DATA_DIR = ROOT / "site" / "sources"
METHODOLOGY_MD = ROOT / "site" / "pages" / "methodology.md"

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

INPUTS = (
    # (key, percentile column, weight column in build_info, label)
    ("need", "p_need", "w_need", "Need"),
    ("ability_to_pay", "p_ability", "w_ability", "Ability to pay"),
    ("headroom", "p_headroom", "w_headroom", "Headroom"),
)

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
        return cls(con, info, config(), names)

    # ---------- helpers ----------

    def _rows(self, sql: str, params: list) -> list[dict]:
        rel = self.con.execute(sql, params)
        cols = [d[0] for d in rel.description]
        return [dict(zip(cols, r)) for r in rel.fetchall()]

    def weights(self) -> dict:
        w = {k: float(self.info[wcol]) for k, _, wcol, _ in INPUTS}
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
        cols = ", ".join(COUNTY_COLUMNS)
        return self._rows(f"SELECT {cols} FROM county WHERE county_fips = ?", [fips])[0]

    def state_rank(self, fips: str) -> int | None:
        r = self.con.execute(
            "SELECT state_rank FROM (SELECT county_fips, rank() OVER (PARTITION BY state ORDER BY score DESC) "
            "AS state_rank FROM county WHERE score_rank IS NOT NULL) WHERE county_fips = ?", [fips]).fetchone()
        return int(r[0]) if r else None

    # ---------- tools ----------

    def top_markets(self, state: str | None = None, tier: str | None = None, n: int = 10) -> dict:
        n = int(n)
        if not 1 <= n <= 50:
            raise AreaError("n must be between 1 and 50.")
        code, t = self.state_code(state), self.tier_name(tier)
        filters = {"state": code, "tier": t, "n": n}
        if t == "Hold":
            return {"filters": filters, "total_matching": 0, "counties": [], "note": HOLD_NOTE}
        where, params = ["score_rank IS NOT NULL"], []
        if code:
            where.append("state = ?")
            params.append(code)
        if t:
            where.append("tier = ?")
            params.append(t)
        w = " AND ".join(where)
        total = self.con.execute(f"SELECT count(*) FROM county WHERE {w}", params).fetchone()[0]
        rows = self._rows(
            f"SELECT score_rank AS national_rank, county_fips, county_name, state, tier, score, fit, "
            f"market_hh, reason FROM county WHERE {w} ORDER BY score DESC, county_fips LIMIT ?", [*params, n])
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
        inputs = []
        for key, pcol, _, label in INPUTS:
            p = max(float(c[pcol]), rank_floor)
            effect = (p / 0.5) ** w[key]          # fit relative to a county at the median on this input
            inputs.append({
                "input": label, "percentile": c[pcol], "weight": round(w[key], 3), "raw": raw[key],
                "effect_on_fit": _r(effect, 3),
                "effect": f"{'raised' if effect >= 1 else 'lowered'} fit by {abs(effect - 1) * 100:.0f}% "
                          f"versus a county at the median on {label.lower()}",
            })
        out.update({
            "national_rank": c["score_rank"], "state_rank": self.state_rank(fips), "score": c["score"],
            "how_the_score_is_made": (f"score = market size ({c['market_hh']:,} households) x fit ({c['fit']}). "
                                      f"Fit is the weighted geometric mean of the three inputs below; a county "
                                      f"at the median on all three has fit 0.5."),
            "market_size": {"market_hh": c["market_hh"], "unserved_hh_unweighted": c["unserved_hh"],
                            "rural_share_unserved": c["rural_share_unserved"], "percentile": c["p_market"],
                            "urban_weight": float(self.info["urban_weight"])},
            "fit": c["fit"], "fit_pct": c["fit_pct"], "score_pct": c["score_pct"],
            "inputs": inputs,
            "why_this_tier": _tier_why(c, floor, self.tier_rules()),
            "tier_rule": _tier_rule(c, floor, self.tier_rules()),
        })
        return out

    def compare_areas(self, areas: list[str]) -> dict:
        if not isinstance(areas, list) or not 2 <= len(areas) <= 5:
            raise AreaError("Give between 2 and 5 counties to compare.")
        fips = [self.resolve(a) for a in areas]
        if len(set(fips)) != len(fips):
            raise AreaError("The same county is listed twice.")
        rows = []
        for f in fips:
            c = self.county(f)
            rows.append({k: c[k] for k in (
                "county_fips", "county_name", "state", "tier", "score_rank", "score", "fit", "market_hh",
                "p_need", "p_ability", "p_headroom", "p_market", "median_hh_income", "share_terrestrial_100_20",
                "satellite_share", "median_down_mbps", "reason")})
        scored = [r for r in rows if r["score_rank"] is not None]
        out = {"counties": rows}
        if scored:
            best = max(scored, key=lambda r: r["score"])
            out["highest_score"] = {"county_fips": best["county_fips"], "county_name": best["county_name"]}
            out["strongest_by_input"] = {
                label: max(scored, key=lambda r: r[pcol])["county_fips"] for _, pcol, _, label in INPUTS}
        return out

    def data_freshness(self, today: dt.date | None = None) -> dict:
        i = self.info
        built = dt.date.fromisoformat(i["built_on"])
        today = today or dt.date.today()
        q = self.con.execute(
            "SELECT count(*), count(share_terrestrial_100_20), count(median_hh_income), "
            "count(*) FILTER (WHERE has_ookla), coalesce(sum(ookla_tests), 0) FROM county").fetchone()
        fcc_as_of = i.get("fcc_as_of") or self.cfg.get("fcc", {}).get("as_of")
        return {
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
        return "\n".join(lines) + "\n"


def _r(v, digits):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), digits)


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
