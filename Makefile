.PHONY: freshness freshness-write celestrak rebuild acs acs-pre-starlink competitors weekend5 fcc-profile county starlink-check diagnose ookla ookla-county score sanity weekend2 site-data site-sample site-install site-dev site mcp eval test

acs:
	uv run --env-file .env python -m smm.ingest_acs

# ACS 2015-2019, before Starlink sold to consumers (weekend 5, conversion-target flag)
acs-pre-starlink:
	uv run --env-file .env python -m smm.ingest_acs --pre-starlink

fcc-profile:
	uv run python -m smm.load_fcc --profile

county:
	uv run python -m smm.build_county_base

starlink-check:
	uv run python -m smm.check_starlink_coverage

diagnose:
	uv run python -m smm.diagnose

ookla:
	uv run python -m smm.ingest_ookla

ookla-county:
	uv run python -m smm.ookla_county

# Weekend 5: 100/20 by technology, providers by name, conversion-target flag
competitors:
	uv run python -m smm.competitors

score:
	uv run python -m smm.score_v1

sanity:
	uv run python -m smm.sanity_v1

weekend2: ookla ookla-county score sanity

weekend5: acs-pre-starlink competitors score sanity

# Site (needs Node 18 or newer). site-data writes the files the site reads;
# commit them so GitHub can build the site without the pipeline.
site-data:
	uv run python -m smm.export_site

# Made-up counties for checking page changes. Don't commit this output.
site-sample:
	uv run python -m smm.site_sample

site-install:
	cd site && npm ci

site-dev:
	cd site && npm run sources && npm run dev

site:
	cd site && npm run sources && npm run build

# MCP server over stdio (Claude Desktop starts it for you; see the README).
mcp:
	uv run smm-mcp

# Ask the server the questions in evals/mcp_eval.yaml and check the answers.
eval:
	uv run python -m smm.mcp_eval

test:
	uv run pytest -q

# Weekend 6: automation. The monthly data-check workflow runs `freshness-write`; you run it too
# after a rebuild, so the badge and the MCP server's data_freshness see the new build.
freshness:
	uv run python -m smm.freshness

freshness-write:
	uv run python -m smm.freshness --write

# One CelesTrak download into data/celestrak/ (git-ignored). CelesTrak allows one download per
# 2-hour update, and the daily workflow already takes one, so run this rarely.
celestrak:
	uv run python -m smm.celestrak --out data/celestrak

# Everything from the downloaded FCC files to the committed site data, then the checks.
# Set the new release in config/weights.yaml first (the data-update issue says what to change).
# The eval's expected numbers come from the old build, so after a real rebuild some may fail:
# update the ones that moved for a real reason.
rebuild: acs acs-pre-starlink county ookla ookla-county competitors score sanity site-data freshness-write test eval
	@echo "Rebuilt. Read the sanity output above, then commit site/sources/, site/static/counties.geojson and docs/freshness.*"
