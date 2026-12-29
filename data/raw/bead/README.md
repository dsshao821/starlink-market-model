# BEAD award files (download by hand)

There is no national file of BEAD awards: each state publishes its own final proposal. The capacity model
(weekend 7) reads them in NTIA's final-proposal format, which BroadbandExpanded (a project of the ACLP at New York
Law School) compiles for every state:

https://broadbandexpanded.com/funding/beadfinalproposaldata

`make fetch-bead` downloads its **LOCATION**, **PROJECT** and **SUBGRANTEE** parquet files (version of August 27,
2026; the URLs are in `config/weights.yaml`, `bead.download`) into this folder as `LOCATION.parquet` and so on. By
hand: save them from that page under those names (the CSVs from its ZIP work too). They are git-ignored. Then:

```bash
make bead-profile   # prints each file's columns and the awards per state, technology and awardee
make bead           # data/processed/bead_locations.parquet: one row per award location in the capacity states
```

If a column isn't found, `make bead-profile` names it; add the real name to `bead.columns` in
`config/weights.yaml`. Please attribute BroadbandExpanded and link back to its page if you publish anything
built on it, and note it isn't a substitute for the states' own data.

## Where else I looked (December 2026)

- **Washington** (Department of Commerce, State Broadband Office, https://www.commerce.wa.gov/wsbo/bead/): the
  final proposal (NTIA approved Feb 26, 2026), a PDF list of awardees and an ArcGIS map of project areas. No
  location-level download.
- **Georgia** (Georgia Technology Authority, https://broadband.georgia.gov/bead-grant-applications): lists of
  eligible locations from the final proposal (unserved, underserved, community anchor institutions), not awards.
  As of August 2026, BroadbandExpanded had Georgia's final proposal as submitted to NTIA, not as approved.
- **NTIA** final proposal overviews give state totals only: Washington 166,564 locations (fixed wireless 63,655,
  fiber 58,577, low-orbit satellite 44,332); Georgia 119,814 (fiber 91,336, cable 14,804, low-orbit satellite
  13,674). `make bead` prints its own totals to compare.

If a state's own location-level file in NTIA's format turns up, put its three files here instead.
