"""MCP server for the Starlink market model (weekend 4).

Read-only. Eight tools over the county scores the site uses, plus two resources:

- top_markets(state, tier, n, conversion_target)   ranked counties with score and a one-line reason
- explain_area(area)             each input, its percentile and how it moved the score
- compare_areas(areas)           2 to 5 counties side by side
- competitor_view(area)          100/20 by technology, providers by name, competitive pressure and
                                 the conversion-target flag (weekend 5)
- what_if(weights, ceiling, take rates, state, n)  re-rank under other weights and capacity assumptions,
                                 and list the counties that change tier (weekend 7)
- export_territory_list(state or region, tier, level)  a CSV shaped like a CRM territory import (weekend 7)
- what_changed(area or state, measure)  coverage and tier changes between FCC releases
- data_freshness()               as-of dates, row counts and the last release check per source
- smm://methodology, smm://data-dictionary

Run it with `uv run smm-mcp` (stdio, for Claude Desktop or Claude Code). See the README.
"""
from __future__ import annotations

import functools
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from smm.mcp_data import AreaError, Model

INSTRUCTIONS = """\
An unofficial model of where Starlink should sell next, built only on public data (FCC National
Broadband Map, Census ACS, Ookla open data). It is not affiliated with SpaceX or Starlink.

It scores US counties (v1). Score = market size (households without terrestrial 100/20 Mbps, urban
ones discounted) x fit (geometric mean of {inputs} percentiles).
{tiers} {competition}

Answer from the tools, and say the numbers come from this model, not from Starlink. Use
explain_area for "why", compare_areas for "X vs Y", {competitor_tool}what_if for "what if the
weights (or the capacity assumptions) were different", export_territory_list for a territory list or CSV,
what_changed for how coverage or tiers moved between FCC releases (say the changes are as reported to the FCC),
and data_freshness before saying how current the data is. Read smm://methodology to explain how a number is made.
"""
TIERS_V1 = ("Tiers are Push, Grow and Low priority. There is no Hold tier in this build: it needs the capacity "
            "model.")
TIERS_HOLD = ("Tiers are Push, Grow, Hold and Low priority. Hold (only in {states}) means a Push or Grow county "
              "where most homes without good internet sit in H3 hexes whose assumed Starlink demand is over an "
              "assumed cell capacity. Those capacity numbers are assumptions, not Starlink data: say so, and use "
              "what_if to show how Hold moves when they change. explain_area also takes an H3 hex id there.")


def instructions(m: Model) -> str:
    tiers = TIERS_HOLD.format(states=" and ".join(m.capacity_states)) if m.has_capacity else TIERS_V1
    if m.has_competition:
        return INSTRUCTIONS.format(tiers=tiers,
            inputs="need, ability to pay, headroom and competition",
            competition=("Competition is low competitive pressure: few cable, fiber or fixed wireless 100/20 "
                         "options per home. A separate conversion-target flag (not in the score) marks counties "
                         "where many homes had high-orbit satellite before Starlink and few can get cable or fiber."),
            competitor_tool="competitor_view for who else sells there and the conversion-target flag, ")
    return INSTRUCTIONS.format(tiers=tiers, inputs="need, ability to pay and headroom",
                               competition="Competition is not in this build's score.", competitor_tool="")

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def friendly(fn):
    """Pass an AreaError's message to the model; the SDK hides the text of other exceptions."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except AreaError as exc:
            raise ToolError(str(exc)) from exc
    return wrapper


def build_server(model: Model | None = None) -> MCPServer:
    m = model or Model.load()
    server = MCPServer("starlink-market-model", instructions=instructions(m))

    @server.tool(annotations=READ_ONLY)
    @friendly
    def top_markets(
        state: Annotated[str | None, Field(description="2-letter code (TX) or state name (Texas). Omit for the whole US.")] = None,
        tier: Annotated[str | None, Field(description="Push, Grow, Hold or Low priority. Omit for all tiers.")] = None,
        # The 1 to 50 limit is in the schema for clients, but checked in mcp_data so the error is plain English.
        n: Annotated[int, Field(description="How many counties to return, 1 to 50.",
                                json_schema_extra={"minimum": 1, "maximum": 50})] = 10,
        conversion_target: Annotated[bool | None, Field(
            description="true: only conversion targets (many homes on high-orbit satellite before Starlink, "
                        "little cable or fiber). false: only counties that aren't. Omit for all.")] = None,
    ) -> dict[str, Any]:
        """Top-scoring counties, optionally in one state and one tier, with score and a one-line reason.
        Returns how many counties match in total, so "which Texas counties are Push?" can be answered
        exactly (ask for n up to 50)."""
        return m.top_markets(state, tier, n, conversion_target)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def explain_area(
        area: Annotated[str, Field(description="County FIPS code (06037), name (Kern County, CA), or an H3 hex id "
                                               "(8528d2dbfffffff) in a state with the capacity model.")],
    ) -> dict[str, Any]:
        """Why a county scores and tiers the way it does: each input with its raw value, percentile,
        weight and how much it raised or lowered fit, the market size, the tier rule it met, and, in the
        capacity states, the capacity check (hexes over the assumed ceiling, BEAD awards, window closing).
        Given an H3 hex id, the hex's homes, assumed demand and ceiling, and its priority."""
        return m.explain_area(area)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def compare_areas(
        areas: Annotated[list[str], Field(description="2 to 5 counties, each a FIPS code or a name such as King County, WA.",
                                          json_schema_extra={"minItems": 2, "maxItems": 5})],
    ) -> dict[str, Any]:
        """Two to five counties side by side: tier, rank, score, fit, the input percentiles and raw values."""
        return m.compare_areas(areas)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def competitor_view(
        area: Annotated[str, Field(description="County FIPS code (06037) or name (Kern County, CA).")],
    ) -> dict[str, Any]:
        """Competition in one county: the share of homes offered 100/20 by cable, fiber and fixed wireless,
        the competitive pressure input and how it moved fit, providers by name (largest terrestrial ones,
        the wireless carriers, satellite ones), and whether it is a conversion target (many homes on
        high-orbit satellite before Starlink, little cable or fiber), with the reason."""
        return m.competitor_view(area)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def what_if(
        weights: Annotated[dict[str, float] | None, Field(
            description="New weights for any of need, ability_to_pay, headroom, competition (relative; the rest keep "
                        "this build's). Example: {\"need\": 0.9}.")] = None,
        ceiling_subscribers_per_cell: Annotated[float | None, Field(
            description="Assumed subscribers one H3 res-5 cell can serve at 100/20, at the reference latitude.")] = None,
        take_rate_unserved: Annotated[float | None, Field(
            description="Assumed share (0 to 1) of homes without terrestrial 100/20 that take Starlink.")] = None,
        take_rate_served: Annotated[float | None, Field(
            description="Assumed share (0 to 1) of homes with terrestrial 100/20 that take Starlink anyway.")] = None,
        hold_min_share: Annotated[float | None, Field(
            description="Share (0 to 1) of a Push or Grow county's unserved homes in hexes over the ceiling that "
                        "makes it Hold.")] = None,
        state: Annotated[str | None, Field(description="Limit the counts and lists to one state. Omit for the US.")] = None,
        n: Annotated[int, Field(description="How many counties to list, 1 to 50.",
                                json_schema_extra={"minimum": 1, "maximum": 50})] = 10,
    ) -> dict[str, Any]:
        """Re-rank the counties under other weights or capacity assumptions: tier counts before and after,
        the counties that change tier, and the new top counties with their old ranks. The capacity numbers
        (cell ceiling, take rates) are assumptions, not Starlink data, which is what this tool is for."""
        return m.what_if(weights, ceiling_subscribers_per_cell, take_rate_unserved, take_rate_served,
                         hold_min_share, state, n)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def export_territory_list(
        state: Annotated[str | None, Field(description="2-letter code or name. Give this or region.")] = None,
        region: Annotated[str | None, Field(description="Census region (Northeast, Midwest, South, West) or "
                                                        "division (Pacific, Mountain, ...). Give this or state.")] = None,
        tier: Annotated[str | None, Field(description="Push, Grow, Hold or Low priority. Omit for all.")] = None,
        level: Annotated[str, Field(description="county, or hex for H3 hexes in the capacity states.")] = "county",
    ) -> dict[str, Any]:
        """A territory list shaped like a CRM import, as CSV text: territory id and name, priority (tier),
        national rank, score, addressable households, flags (conversion target, window closing) and a
        one-line rationale. Up to 500 rows; narrow by tier or state for more."""
        return m.export_territory_list(state, region, tier, level)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def what_changed(
        area: Annotated[str | None, Field(description="One county (FIPS or name) to follow across releases. "
                                                      "Omit for a state or the US.")] = None,
        state: Annotated[str | None, Field(description="2-letter code or name. Omit for the whole US.")] = None,
        measure: Annotated[str, Field(description="Which coverage to rank counties by: fiber, fixed_wireless, "
                                                  "cable or terrestrial (any of them), all at 100/20.")] = "fiber",
        from_release: Annotated[str | None, Field(description="Earlier FCC as-of date (YYYY-MM-DD). "
                                                              "Omit for the oldest.")] = None,
        to_release: Annotated[str | None, Field(description="Later FCC as-of date. Omit for the newest.")] = None,
        n: Annotated[int, Field(description="How many gaining and losing counties to list, 1 to 50.",
                                json_schema_extra={"minimum": 1, "maximum": 50})] = 10,
    ) -> dict[str, Any]:
        """What changed between FCC releases, such as which counties gained fiber or fixed wireless: coverage
        before and after, the counties with the largest gains and losses, and tier moves. Given an area, that
        county's coverage and tier in each release. Changes are what providers reported, not verified builds: a
        county with providers_dropped has a large provider that stopped being reported, so say so."""
        return m.what_changed(area, state, measure, from_release, to_release, n)

    @server.tool(annotations=READ_ONLY)
    @friendly
    def data_freshness() -> dict[str, Any]:
        """When the data was built, the as-of date of each source, how many counties each covers, and
        the last monthly check for newer source releases."""
        return m.data_freshness()

    @server.resource("smm://methodology", name="methodology", mime_type="text/markdown",
                     description="How the score and tiers are made, with this build's weights.")
    def methodology() -> str:
        return m.methodology()

    @server.resource("smm://data-dictionary", name="data-dictionary", mime_type="text/markdown",
                     description="What each column the tools return means.")
    def data_dictionary() -> str:
        return m.data_dictionary()

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
