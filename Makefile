.PHONY: acs fcc-profile county starlink-check diagnose ookla ookla-county score sanity weekend2 test

acs:
	uv run --env-file .env python -m smm.ingest_acs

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

score:
	uv run python -m smm.score_v1

sanity:
	uv run python -m smm.sanity_v1

weekend2: ookla ookla-county score sanity

test:
	uv run pytest -q
