.PHONY: acs fcc-profile county starlink-check diagnose test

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

test:
	uv run pytest -q
