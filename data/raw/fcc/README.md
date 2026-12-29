# FCC files (download by hand)

The National Broadband Map's download page needs a browser, so these are manual. The monthly
`data-check` workflow tells you when a newer "As of" date is out (with an FCC API token, see the
README's Automation section). From the map's Data Download page, pick the newest
"As of" date, then the nationwide files:

| Save as | File on the download page |
| --- | --- |
| `geo_summary.csv` | Fixed Broadband Summary by Geography Type (state, county, CD, tribal, CBSA) |
| `provider_summary.csv` | Provider Summary by Geography Type |
| `provider_list.csv` | Provider List |

Unzip into this folder with those names. They are git-ignored.
Expected columns are checked in `src/smm/load_fcc.py`; it fails with a clear message if they differ.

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
