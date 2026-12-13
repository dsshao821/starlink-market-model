# Starlink market model (unofficial)

**Where should Starlink sell next, and where should it hold back?** A public, reproducible model that scores US counties (and later Starlink-cell-sized hexes) on unmet demand, ability to pay, competition and likely network capacity.

> Unofficial personal project. Not affiliated with or endorsed by SpaceX or Starlink.
> This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

## Takeaway

Where Starlink is available can't tell you where to sell it, because the FCC's broadband map lists it almost everywhere. In at least 9 of 10 US counties, Starlink's listed residential coverage rounds to 100%. Only 3 of 3,232 counties fall below 70%, at about 1% each, and why is still unconfirmed (see Known data issues). So coverage stays out of the score, and the model ranks counties on what does vary: unmet demand, ability to pay, competing service and network capacity.

## Status

| Milestone | State |
| --- | --- |
| 1. Data in (FCC county summaries + ACS) | done |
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

### Known data issues

- **Connecticut geography.** ACS 2020-2024 reports Connecticut as 9 planning regions, but the FCC still uses the 8 old counties. `make acs` pulls Connecticut at town level and rolls the towns up to the old counties with the Census crosswalk in `data/reference/`. Counts are summed and the ingest stops if households don't add up. Median income is the household-weighted average of town medians, so it is an approximation for those 8 counties.
- **Three counties with ~1% Starlink coverage.** In the FCC provider summary, Starlink shows 0.97% in Beaver County, PA (42007), 1.28% in Westmoreland County, PA (42129) and 1.51% in Cecil County, MD (24015). These are not a scaling error: the file uses a 0-1 scale and the raw and scaled values match. They are outliers, since the next lowest county is Los Alamos, NM at 72.9%, and their neighbours (Allegheny, Washington, Harford) are at about 99.9%. Likely a reporting quirk in the FCC data, such as a partial filing, but unconfirmed. With 3 of 3,232 counties affected, the conclusion that Starlink coverage barely varies is unchanged. They are left as reported rather than corrected.
- **Territories.** 11 FCC rows (American Samoa, Guam, Northern Mariana Islands, US Virgin Islands) have no ACS row because ACS county data covers only the states, DC and Puerto Rico. They are outside the model.

## What I'd do with internal data

_Orders and churn from the CRM, real cell capacity, install lead times._
