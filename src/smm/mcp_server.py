"""MCP server for the Starlink market model (weekend 4).

Read-only. Four tools over the county scores the site uses, plus two resources:

- top_markets(state, tier, n, conversion_target)   ranked counties with score and a one-line reason
- explain_area(area)             each input, its percentile and how it moved the score
- compare_areas(areas)           2 to 5 counties side by side
- competitor_view(area)          100/20 by technology, providers by name, competitive pressure and
                                 the conversion-target flag (weekend 5)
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
Tiers are Push, Grow and Low priority. There is no Hold tier yet: it needs the capacity model,
which is a later milestone. {competition}

Answer from the tools, and say the numbers come from this model, not from Starlink. Use
explain_area for "why", compare_areas for "X vs Y", {competitor_tool}and data_freshness before saying
how current the data is. Read smm://methodology to explain how a number is made.
"""


def instructions(m: Model) -> str:
    if m.has_competition:
        return INSTRUCTIONS.format(
            inputs="need, ability to pay, headroom and competition",
            competition=("Competition is low competitive pressure: few cable, fiber or fixed wireless 100/20 "
                         "options per home. A separate conversion-target flag (not in the score) marks counties "
                         "where many homes had high-orbit satellite before Starlink and few can get cable or fiber."),
            competitor_tool="competitor_view for who else sells there and the conversion-target flag, ")
    return INSTRUCTIONS.format(inputs="need, ability to pay and headroom",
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
        tier: Annotated[str | None, Field(description="Push, Grow or Low priority. Omit for all tiers.")] = None,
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
        area: Annotated[str, Field(description="County FIPS code (06037) or name (Kern County, CA).")],
    ) -> dict[str, Any]:
        """Why a county scores and tiers the way it does: each input with its raw value, percentile,
        weight and how much it raised or lowered fit, the market size, and the tier rule it met."""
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
