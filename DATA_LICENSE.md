# Data license

The code in this repository is under the MIT License (see `LICENSE`). The data is not.

## Data derived from Ookla: CC BY-NC-SA 4.0

The county scores use Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps, which Ookla publishes under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Anything derived from that data is shared under the same license: attribution required, noncommercial use only, and adaptations shared under the same terms. That covers:

- `site/sources/counties/county_score.csv` (committed; feeds the site)
- `site/sources/counties/county_history.csv` (the tier column; its coverage and household columns are FCC and Census)
- `site/sources/meta/sensitivity.csv`, `site/sources/meta/sensitivity_top.csv` and `docs/tier-map.svg` (weekend 8; recomputed scores, ranks and tiers from `county_score.csv`)
- the scores, ranks, tiers and tables published on the site
- `data/processed/ookla_county.parquet` and the `county_score_v1` table, if you build them locally with the pipeline

Attribution: Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps. Based on this project's analysis of Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps for Q3 2026. Ookla trademarks used under license and reprinted with permission.

## Other sources

- FCC National Broadband Map data and Census ACS and boundary data are US government works in the public domain. `site/static/counties.geojson` holds only Census county outlines, names and FIPS codes. `site/sources/counties/county_providers.csv` and `county_provider_history.csv` hold only FCC provider names and coverage shares, so they are not Ookla-derived.
- `site/sources/counties/hex_capacity.csv` (weekend 7) holds hex totals from FCC location files, BEAD award
  counts from BroadbandExpanded's compilation of state final proposals (attributed in the README) and a latitude
  factor from CelesTrak shell counts. It is not Ookla-derived. No location ids are committed: they come from the
  FCC's Location Fabric, licensed through CostQuest.
- Census API use follows the Census Bureau's API terms. This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

This is an unofficial personal project, not affiliated with or endorsed by SpaceX, Starlink or Ookla.
