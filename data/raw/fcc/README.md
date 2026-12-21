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
