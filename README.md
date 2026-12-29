# Starlink market model: builds by FCC release

Written by the rebuild workflow on main (`python -m smm.pipeline`). One folder per FCC release,
`releases/release=<as-of date>/`, replaced whole on each rebuild of that release (git history keeps earlier builds):

- `manifest.json`: sources, input file hashes and schemas, steps and timings, contract and quality findings, output row counts and content hashes.
- `report.md`: the same, for people.
- Derived parquet: county inputs, score and tiers, competitors, providers, Ookla county speeds, and (for the release on the site) hex and county capacity.

`index.csv` lists every release with its sources and tier counts.

Built from FCC National Broadband Map data, Census ACS, Ookla open data (CC BY-NC-SA 4.0, so the Ookla-derived columns are too: see DATA_LICENSE.md on main), CelesTrak and BroadbandExpanded's BEAD compilation. No location-level data is published.
