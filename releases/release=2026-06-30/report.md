## Rebuild of FCC release 2026-06-30 (latest): **built**

Sources: FCC as of 2026-06-30, ACS 2020-2024 5-year, Ookla 2026 Q3, CelesTrak snapshot 2026-12-28. Capacity model: WA, GA

Tiers: Low priority 1,553, Grow 976, Push 624, Hold 67, Insufficient data 1 (3,221 counties)

No county changed tier against the committed site data.

Every source matched its contract; no schema drift or output swings.

### Tests and eval

- unit tests: passed
- MCP eval: passed

### Steps

| Step | Result | Seconds | Free disk (GB) |
| --- | --- | ---: | ---: |
| fetch_summaries | ok | 34.6 | 112.1 |
| fetch_raw | ok | 142.3 | 111.6 |
| fetch_raw | ok | 3.9 | 111.6 |
| fetch Ookla tiles | ok | 8.3 | 111.3 |
| celestrak-latest | ok | 0.3 | 111.3 |
| hash inputs | ok | 0.7 | 111.3 |
| unzip location files | ok | 14.9 | 107.0 |
| check contracts and schema drift | ok | 9.8 | 107.0 |
| ingest_acs | ok | 51.2 | 107.0 |
| ingest_acs | ok | 145.4 | 107.0 |
| build_county_base | ok | 1 | 107.0 |
| ingest_ookla | ok | 0.7 | 107.0 |
| ookla_county | ok | 9 | 106.9 |
| competitors | ok | 1.4 | 106.9 |
| score_v1 | ok | 0.2 | 106.9 |
| sanity_v1 | ok | 0.3 | 106.9 |
| locations | ok | 13.9 | 106.8 |
| bead | ok | 0.3 | 111.6 |
| capacity | ok | 1.6 | 111.6 |
| capacity_check | ok | 0.3 | 111.6 |
| export_site | ok | 2.2 | 111.6 |
| sensitivity | ok | 3.5 | 111.6 |
| tier_map | ok | 0.3 | 111.6 |
| freshness | ok | 0.9 | 111.6 |
| pytest | ok | 13.7 | 111.6 |
| mcp_eval | ok | 1.6 | 111.6 |

Free disk at the start: 112.3 GB; least during the run: 106.8 GB. Raw files checked against the contracts (unzipped): 5.3 GB.

### Inputs

| File | MB | sha256 |
| --- | ---: | --- |
| raw/fcc/geo_summary.csv | 90.6 | `a93a4236c4bb` |
| raw/fcc/locations/GA/bdc_13_Cable_fixed_broadband_J26_22dec2026.zip | 21.1 | `1397d282cda5` |
| raw/fcc/locations/GA/bdc_13_Copper_fixed_broadband_J26_22dec2026.zip | 12.7 | `75137ac6675c` |
| raw/fcc/locations/GA/bdc_13_FibertothePremises_fixed_broadband_J26_22dec2026.zip | 23.1 | `456308126274` |
| raw/fcc/locations/GA/bdc_13_GSOSatellite_fixed_broadband_J26_22dec2026.zip | 119.6 | `1c53c2119d1b` |
| raw/fcc/locations/GA/bdc_13_LicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 88.4 | `ead01d3ea195` |
| raw/fcc/locations/GA/bdc_13_NGSOSatellite_fixed_broadband_J26_22dec2026.zip | 25.9 | `673f3555e87c` |
| raw/fcc/locations/GA/bdc_13_UnlicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 0.1 | `1cbd3919ea9d` |
| raw/fcc/locations/GA/bdc_13_fixed_broadband_served_unserved_J26_22dec2026.zip | 17.6 | `ac0b1ef7f212` |
| raw/fcc/locations/WA/bdc_53_Cable_fixed_broadband_J26_22dec2026.zip | 12.7 | `57bc13b85bd9` |
| raw/fcc/locations/WA/bdc_53_Copper_fixed_broadband_J26_22dec2026.zip | 5.2 | `685bb53e9485` |
| raw/fcc/locations/WA/bdc_53_FibertothePremises_fixed_broadband_J26_22dec2026.zip | 7.5 | `8a5e22592b97` |
| raw/fcc/locations/WA/bdc_53_GSOSatellite_fixed_broadband_J26_22dec2026.zip | 78.2 | `37f1c0bde238` |
| raw/fcc/locations/WA/bdc_53_LBRFixedWireless_fixed_broadband_J26_22dec2026.zip | 1.6 | `7991e938f256` |
| raw/fcc/locations/WA/bdc_53_LicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 56.2 | `82a36de1eee2` |
| raw/fcc/locations/WA/bdc_53_NGSOSatellite_fixed_broadband_J26_22dec2026.zip | 15.5 | `b04ca2420ed6` |
| raw/fcc/locations/WA/bdc_53_UnlicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 4.9 | `6979668fcab3` |
| raw/fcc/locations/WA/bdc_53_fixed_broadband_served_unserved_J26_22dec2026.zip | 10.3 | `1395d8f6d35a` |
| raw/fcc/provider_list.csv | 0.2 | `97bac4e2c3c9` |
| raw/fcc/provider_summary.csv | 37.7 | `358b3bc44255` |
| data/raw/ookla/fixed_2026q3.parquet | 365.1 | `989168fd0643` |
| data/raw/bead/LOCATION.parquet | 13.9 | `6bf102dc883a` |
| data/raw/bead/PROJECT.parquet | 0.3 | `98770767f42d` |
| data/raw/bead/SUBGRANTEE.parquet | 0.0 | `bc9e03a994f8` |
| data/celestrak/starlink_shells_latest.csv | 0.0 | `1e49f89c8196` |

### Published outputs

| File | Rows | Content hash |
| --- | ---: | --- |
| county_base.parquet | 3221 | `4b7dce0baa2f` |
| county_competitors.parquet | 3232 | `3c07c31e1e0f` |
| county_providers.parquet | 41121 | `678a9a908a99` |
| ookla_county.parquet | 3220 | `f26eae0999e6` |
| county_score.parquet | 3221 | `ddfcedb30b85` |
| county_capacity.parquet | 198 | `4eb88486cfec` |
| hex_capacity.parquet | 2612 | `a74219f72533` |
| capacity_meta.json |  | `` |

Input key `208f72491c5930b8`, code `cfec078f3c56f6b3`, commit `12d8f7731f`, built 2026-12-29T17:19:46+00:00.
