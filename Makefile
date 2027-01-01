.PHONY: history pipeline pipeline-plan pipeline-latest backfill contracts fetch-fcc-summaries sensitivity tier-map fetch-raw fetch-fcc fetch-bead fcc-locations bead-profile bead celestrak-latest capacity capacity-check bead-ulfw weekend7 territory-list freshness freshness-write celestrak rebuild acs acs-pre-starlink competitors weekend5 fcc-profile county starlink-check diagnose ookla ookla-county score sanity weekend2 site-data site-sample site-install site-dev site mcp eval test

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

# Weekend 7: the capacity model for the states in capacity.states (WA, GA and CA). Needs the FCC location
# files (data/raw/fcc/README.md), the BEAD award files (data/raw/bead/README.md) and `make score`.
# Downloads for weekend 7: FCC location files (needs FCC_USERNAME and FCC_API_TOKEN in .env) and BEAD awards.
fetch-raw: fetch-fcc-summaries fetch-bead fetch-fcc

# The three nationwide FCC files the county score reads (geo_summary, provider_summary, provider_list).
fetch-fcc-summaries:
	uv run --env-file .env python -m smm.fetch_summaries

fetch-fcc:
	uv run --env-file .env python -m smm.fetch_raw fcc

fetch-bead:
	uv run python -m smm.fetch_raw bead

fcc-locations:
	uv run python -m smm.locations

bead-profile:
	uv run python -m smm.bead --profile

bead:
	uv run python -m smm.bead

# Copy the newest CelesTrak shell counts from the celestrak-snapshots branch (no download from CelesTrak).
celestrak-latest:
	mkdir -p data/celestrak
	git fetch origin celestrak-snapshots
	git show origin/celestrak-snapshots:starlink_shells_latest.csv > data/celestrak/starlink_shells_latest.csv
	git show origin/celestrak-snapshots:starlink_daily.csv > data/celestrak/starlink_daily.csv
	@echo "Copied the CelesTrak snapshot: last line of starlink_daily.csv below"
	@tail -n 1 data/celestrak/starlink_daily.csv

capacity:
	uv run python -m smm.capacity

capacity-check:
	uv run python -m smm.capacity_check

# The BEAD share with BEAD's own definition of service (unlicensed fixed wireless doesn't count), side by side
# with the model's. Prints only. Needs location files built after served_100_20_reliable was added
# (rerun `make fcc-locations`).
bead-ulfw:
	uv run python -m smm.bead_ulfw

weekend7: fetch-raw fcc-locations bead celestrak-latest capacity capacity-check site-data history

# A territory list shaped like a CRM import, from the committed site data. Any of STATE, REGION, TIER, LEVEL:
#   make territory-list STATE=WA TIER=Push        make territory-list REGION=Pacific LEVEL=county
territory-list:
	uv run python -m smm.territory $(if $(STATE),--state "$(STATE)") $(if $(REGION),--region "$(REGION)") $(if $(TIER),--tier "$(TIER)") $(if $(LEVEL),--level "$(LEVEL)")

# Site (needs Node 18 or newer). site-data writes the files the site reads;
# commit them so GitHub can build the site without the pipeline.
site-data:
	uv run python -m smm.export_site

# Made-up counties for checking page changes. Don't commit this output.
site-sample:
	uv run python -m smm.site_sample

# The homepage's MCP examples: asks the real MCP server a few questions on the site data and writes
# site/components/mcpExamples.json (git-ignored). site-dev and site run it, so the answers always match the data.
.PHONY: site-examples
site-examples:
	uv run python -m smm.site_examples

site-install:
	cd site && npm ci

site-dev: site-examples
	cd site && npm run sources && npm run dev

site: site-examples
	cd site && npm run sources && npm run build

# County coverage and tier by FCC release (site/sources/counties/county_history.csv), for what_changed.
# BUILDS is a data-builds checkout, to add older releases: make history BUILDS=builds
history:
	uv run python -m smm.history $(if $(BUILDS),--builds "$(BUILDS)")

# Weekend 8: move each weight and capacity assumption 20% down and up (and all of them at once, 200 random
# draws), and see what happens to the top 25 and the tiers. Reads the committed site data; writes the two
# tables the site's write-up and methodology show (site/sources/meta/sensitivity*.csv).
sensitivity:
	uv run python -m smm.sensitivity --write

# Weekend 8: the tier map in the README (docs/tier-map.svg), drawn from the committed site data.
tier-map:
	uv run python -m smm.tier_map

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
rebuild: acs acs-pre-starlink county ookla ookla-county competitors score sanity fcc-locations bead celestrak-latest capacity capacity-check site-data history sensitivity tier-map freshness-write test eval
	@echo "Rebuilt. Read the sanity output above, then commit site/sources/, site/static/counties.geojson, docs/tier-map.svg and docs/freshness.*"

# The automated rebuild (smm.pipeline; .github/workflows/rebuild.yml runs it in GitHub Actions).
# Everything from the downloads to the site data, for one FCC release, in build/release=<as-of>/.
# Needs FCC_USERNAME, FCC_API_TOKEN and CENSUS_API_KEY in .env. RELEASE is latest, config or an as-of date.
RELEASE ?= config
pipeline:
	uv run --env-file .env python -m smm.pipeline run --release $(RELEASE)

# What a run would do, without downloading or building anything (it still asks the FCC for the newest release).
pipeline-plan:
	uv run --env-file .env python -m smm.pipeline plan --release $(RELEASE)

pipeline-latest:
	uv run --env-file .env python -m smm.pipeline run --release latest

# One older FCC release, county layer only: make backfill RELEASE=2025-12-31
backfill:
	@echo "$(RELEASE)" | grep -qE '^[0-9]{4}-[0-9]{2}-[0-9]{2}$$' || { echo "Give an FCC as-of date: make backfill RELEASE=2025-12-31"; exit 1; }
	uv run --env-file .env python -m smm.pipeline run --release $(RELEASE)

# Check the raw files in data/raw/ against config/contracts.yaml.
contracts:
	uv run python -m smm.contracts
