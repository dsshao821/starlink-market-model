# Starlink market model (unofficial)

**Where should Starlink sell next, and where should it hold back?** A public, reproducible model that scores US counties (and later Starlink-cell-sized hexes) on unmet demand, ability to pay, competition and likely network capacity.

> Unofficial personal project. Not affiliated with or endorsed by SpaceX or Starlink.
> This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

## Takeaway

_To be written once the data says something. One paragraph, one number._

## Status

| Milestone | State |
| --- | --- |
| 1. Data in (FCC county summaries + ACS) | in progress |
| 2. Speeds and v1 score | not started |
| 3. Ship v1 site | not started |
| 4. MCP server | not started |
| 5. Competitor layer | not started |
| 6. Automation | not started |
| 7. Capacity model | not started |
| 8. Polish | not started |

## Quick start

```bash
uv sync
cp .env.example .env          # paste your Census API key into .env
make acs                      # pull ACS county tables -> data/processed/acs_county.parquet
# download the FCC files by hand: see data/raw/fcc/README.md
make fcc-profile              # print the label values in the FCC files; set them in config/weights.yaml
make county                   # build data/processed/county_base.parquet
make starlink-check           # how much does Starlink coverage vary by county?
make diagnose                 # list unmatched counties and the lowest Starlink coverage
make test
```

## Data sources

| Source | Use | License |
| --- | --- | --- |
| FCC National Broadband Map (BDC) | availability by provider and technology | US government, public |
| Census ACS 5-year (2020-2024) | income, households, internet subscriptions | public domain; Census API terms |
| Ookla open data (milestone 2) | fixed speed tiles | CC BY-NC-SA 4.0 |
| CelesTrak GP data (milestone 6) | Starlink orbital elements | CelesTrak usage policy |

## Method, assumptions and limits

_Filled in as the model is built. Every weight lives in `config/weights.yaml`._

## What I'd do with internal data

_Orders and churn from the CRM, real cell capacity, install lead times._
