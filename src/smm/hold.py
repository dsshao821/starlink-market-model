"""Weekend 7: the Hold rule, in one place for the pipeline (smm.capacity) and the MCP what_if tool.

Input is a table of hex parts: one row per (hex, county), because a hex can straddle a county line.
Each part has its residential homes split into unserved (no terrestrial 100/20) and served, and the
hex's latitude factor and area scale repeated on every part.

For each hex:
    demand  = unserved x take_rate_unserved + served x take_rate_served     (assumed subscribers)
    ceiling = ceiling_subscribers_per_cell x latitude factor x area scale   (assumed capacity)
    a hex is over the ceiling when demand > ceiling

For each county with hexes: hold_share = its unserved homes in hexes over the ceiling / all its unserved
homes. A county that would be Push or Grow becomes Hold when hold_share >= hold_min_share. Low priority
stays Low priority: Hold means strong demand in an area that is likely congested.

Every number here is an assumption (config/weights.yaml, capacity section). Starlink's real cell
capacity isn't public.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import duckdb

HOLD_FROM = ("Push", "Grow")


@dataclass(frozen=True)
class Params:
    ceiling_subscribers_per_cell: float
    take_rate_unserved: float
    take_rate_served: float
    hold_min_share: float

    @classmethod
    def from_config(cls, cap: dict) -> "Params":
        return cls(float(cap["ceiling_subscribers_per_cell"]), float(cap["take_rate_unserved"]),
                   float(cap["take_rate_served"]), float(cap["hold_min_share"]))

    def check(self) -> "Params":
        if not self.ceiling_subscribers_per_cell > 0:
            raise ValueError("The cell ceiling must be more than 0 subscribers.")
        for name in ("take_rate_unserved", "take_rate_served", "hold_min_share"):
            v = getattr(self, name)
            if not 0 <= v <= 1:
                raise ValueError(f"{name} must be between 0 and 1 (a share), not {v}.")
        return self

    def with_(self, **changes) -> "Params":
        return replace(self, **{k: float(v) for k, v in changes.items() if v is not None})

    def as_dict(self) -> dict:
        return asdict(self)


def hex_sql(parts: str) -> str:
    """Per hex: homes, demand, ceiling, and whether it is over. Parameters: ceiling, take unserved, take served."""
    return f"""
        SELECT h3, any_value(state) AS state, any_value(lat) AS lat, any_value(lon) AS lon,
               any_value(lat_factor) AS lat_factor,
               sum(residential) AS residential, sum(unserved) AS unserved, sum(served) AS served,
               sum(unserved) * $take_u + sum(served) * $take_s AS demand,
               $ceiling * any_value(lat_factor) * any_value(area_scale) AS ceiling,
               sum(unserved) * $take_u + sum(served) * $take_s
                 > $ceiling * any_value(lat_factor) * any_value(area_scale) AS over_ceiling
        FROM {parts}
        GROUP BY h3
    """


def county_sql(parts: str) -> str:
    """Per county: unserved homes, how many are in hexes over the ceiling, and hex counts."""
    return f"""
        WITH hx AS ({hex_sql(parts)})
        SELECT p.county_fips,
               any_value(p.state)                                                     AS state,
               sum(p.residential)                                                     AS residential,
               sum(p.unserved)                                                        AS unserved,
               coalesce(sum(p.unserved) FILTER (WHERE hx.over_ceiling), 0)            AS unserved_in_hold,
               coalesce(sum(p.unserved) FILTER (WHERE hx.over_ceiling), 0) / nullif(sum(p.unserved), 0) AS hold_share,
               count(DISTINCT p.h3)                                                   AS hexes,
               count(DISTINCT p.h3) FILTER (WHERE hx.over_ceiling)                    AS hold_hexes
        FROM {parts} p JOIN hx USING (h3)
        GROUP BY p.county_fips
    """


def _args(p: Params) -> dict:
    return {"ceiling": p.ceiling_subscribers_per_cell, "take_u": p.take_rate_unserved, "take_s": p.take_rate_served}


def hexes(con: duckdb.DuckDBPyConnection, parts: str, p: Params) -> list[dict]:
    rel = con.execute(hex_sql(parts) + " ORDER BY h3", _args(p))
    cols = [d[0] for d in rel.description]
    return [dict(zip(cols, r)) for r in rel.fetchall()]


def counties(con: duckdb.DuckDBPyConnection, parts: str, p: Params) -> dict[str, dict]:
    rel = con.execute(county_sql(parts) + " ORDER BY county_fips", _args(p))
    cols = [d[0] for d in rel.description]
    return {r[0]: dict(zip(cols, r)) for r in rel.fetchall()}


def tier(tier_v1: str | None, hold_share: float | None, p: Params) -> str | None:
    """The county's tier once the capacity check is applied."""
    if tier_v1 in HOLD_FROM and hold_share is not None and hold_share >= p.hold_min_share:
        return "Hold"
    return tier_v1
