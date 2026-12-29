# FCC files

The rebuild workflow (`.github/workflows/rebuild.yml`, `docs/pipeline.md`) downloads all of these itself. On your
own machine, put `FCC_USERNAME` and `FCC_API_TOKEN` in `.env` (your FCC National Broadband Map account's email and
API token, the same values as the GitHub secrets) and run `make fetch-raw`, which runs the two downloads below.

## Nationwide summaries (the county score)

`make fetch-fcc-summaries` (`smm.fetch_summaries`) asks the FCC's public data API for the files of the release in
`fcc.as_of` and saves them under these names. `uv run --env-file .env python -m smm.fetch_summaries --list` shows
which files it would pick.

| Saved as | File in the FCC's listing |
| --- | --- |
| `geo_summary.csv` | Fixed Broadband Summary by Geography Type (state, county, CD, tribal, CBSA) |
| `provider_summary.csv` | Provider Summary by Geography Type |
| `provider_list.csv` | Provider List |

They are git-ignored. `config/contracts.yaml` lists the columns and label values the pipeline needs; `make
contracts` checks them, and `src/smm/load_fcc.py` also fails with a clear message if they differ.

**By hand,** if the API won't cooperate: from the map's Data Download page, pick the "As of" date in `fcc.as_of`,
then the nationwide files above. Unzip into this folder with those names.

## Location files for the capacity model (weekend 7)

**The quick way:** put `FCC_USERNAME` and `FCC_API_TOKEN` in `.env` (your FCC account's email and API token, the
same values as the GitHub secrets) and run `make fetch-fcc`. It asks the FCC's public data API for the files of the
release in `fcc.as_of` and saves one ZIP per state and technology here. `uv run --env-file .env python -m
smm.fetch_raw fcc --list` lists them without downloading. Running it again only fetches what's missing.

**By hand,** if the API won't cooperate:

The capacity model needs the location-level files for each state in `capacity.states` (Washington, Georgia and California).
On the same Data Download page, with the same "As of" date as the files above (`fcc.as_of` in
`config/weights.yaml`; `make fcc-locations` stops if they differ), open **Fixed Broadband**, pick the state and
download every technology:

- Copper, Cable, Fiber to the Premises
- Geostationary Satellite and **Non-geostationary Satellite** (Starlink; needed)
- Unlicensed, Licensed and Licensed-by-Rule Fixed Wireless, and Other

Each is a ZIP named like `bdc_53_Cable_fixed_broadband_J26_10dec2026.zip` (53 is Washington, 13 Georgia, 06 California; J26 is
June 30, 2026). Put them, zipped or unzipped, in:

```
data/raw/fcc/locations/WA/
data/raw/fcc/locations/GA/
data/raw/fcc/locations/CA/
```

The fixed wireless and satellite files are the largest (several GB unzipped in a big state; California's set is about three times Washington's). Once `make fcc-locations` has written `data/processed/locations_<st>.parquet`, the unzipped CSVs can be deleted; the ZIPs are enough to rebuild. Only hex totals leave your
machine: the location ids come from the FCC's Location Fabric, licensed through CostQuest, and are never committed.
