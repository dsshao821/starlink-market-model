.PHONY: acs acs-pre-starlink competitors weekend5 fcc-profile county starlink-check diagnose ookla ookla-county score sanity weekend2 site-data site-sample site-install site-dev site mcp eval test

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
