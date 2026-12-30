## Rebuild of FCC release 2026-06-30 (latest): **built**

Sources: FCC as of 2026-06-30, ACS 2020-2024 5-year, Ookla 2026 Q3, CelesTrak snapshot 2026-12-29. Capacity model: WA, GA, CA

Tiers: Low priority 1,553, Grow 972, Push 608, Hold 87, Insufficient data 1 (3,221 counties)

Window closing: 141 counties. Terrestrial BEAD award homes the FCC map already lists with terrestrial 100/20 (left out): CA 138,939 of 192,363, GA 50,001 of 101,044, WA 36,819 of 117,938.

No county changed tier against the committed site data.

Every source matched its contract; no schema drift or output swings.

### Tests and eval

- unit tests: passed
- MCP eval: passed

### Steps

| Step | Result | Seconds | Free disk (GB) |
| --- | --- | ---: | ---: |
| fetch_summaries | ok | 34.6 | 112.1 |
| fetch_raw | ok | 233.5 | 110.6 |
| fetch_raw | ok | 4.1 | 110.6 |
| fetch Ookla tiles | ok | 6.2 | 110.2 |
| celestrak-latest | ok | 0.4 | 110.2 |
| hash inputs | ok | 1.3 | 110.2 |
| unzip location files | ok | 53.8 | 98.7 |
| check contracts and schema drift | ok | 48 | 98.7 |
| ingest_acs | ok | 5 | 98.7 |
| ingest_acs | ok | 3 | 98.7 |
| build_county_base | ok | 1 | 98.7 |
| ingest_ookla | ok | 0.9 | 98.7 |
| ookla_county | ok | 9.1 | 98.7 |
| competitors | ok | 1.4 | 98.6 |
| score_v1 | ok | 0.2 | 98.6 |
| sanity_v1 | ok | 0.3 | 98.6 |
| locations | ok | 52.1 | 98.4 |
| bead | ok | 0.4 | 111.5 |
| capacity | ok | 3.4 | 111.5 |
| capacity_check | ok | 0.3 | 111.5 |
| export_site | ok | 2.2 | 111.5 |
| sensitivity | ok | 3.5 | 111.5 |
| tier_map | ok | 0.3 | 111.5 |
| freshness | ok | 0.7 | 111.5 |
| pytest | ok | 15.3 | 111.4 |
| mcp_eval | ok | 1.6 | 111.4 |

Free disk at the start: 112.3 GB; least during the run: 98.4 GB. Raw files checked against the contracts (unzipped): 13.6 GB.

### Inputs

| File | MB | sha256 |
| --- | ---: | --- |
| raw/fcc/geo_summary.csv | 90.6 | `a93a4236c4bb` |
| raw/fcc/locations/CA/bdc_06_Cable_fixed_broadband_J26_22dec2026.zip | 126.9 | `e62b76262150` |
| raw/fcc/locations/CA/bdc_06_Copper_fixed_broadband_J26_22dec2026.zip | 25.2 | `fdb85eb1874e` |
| raw/fcc/locations/CA/bdc_06_FibertothePremises_fixed_broadband_J26_22dec2026.zip | 70.5 | `760a4ddd608a` |
| raw/fcc/locations/CA/bdc_06_GSOSatellite_fixed_broadband_J26_22dec2026.zip | 361.3 | `7a270885686d` |
| raw/fcc/locations/CA/bdc_06_LBRFixedWireless_fixed_broadband_J26_22dec2026.zip | 9.8 | `09702eba1531` |
| raw/fcc/locations/CA/bdc_06_LicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 266.7 | `0b9e280b9665` |
| raw/fcc/locations/CA/bdc_06_NGSOSatellite_fixed_broadband_J26_22dec2026.zip | 131.2 | `8a5cacb5e334` |
| raw/fcc/locations/CA/bdc_06_Other_fixed_broadband_J26_22dec2026.zip | 0.0 | `4429cf8ccffd` |
| raw/fcc/locations/CA/bdc_06_UnlicensedFixedWireless_fixed_broadband_J26_22dec2026.zip | 31.8 | `eeda02897b20` |
| raw/fcc/locations/CA/bdc_06_fixed_broadband_served_unserved_J26_22dec2026.zip | 36.4 | `417441367bc3` |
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
| data/celestrak/starlink_shells_latest.csv | 0.0 | `83e41a21425e` |

### Published outputs

| File | Rows | Content hash |
| --- | ---: | --- |
| county_base.parquet | 3221 | `4b7dce0baa2f` |
| county_competitors.parquet | 3232 | `3c07c31e1e0f` |
| county_providers.parquet | 41121 | `678a9a908a99` |
| ookla_county.parquet | 3220 | `f26eae0999e6` |
| county_score.parquet | 3221 | `ddfcedb30b85` |
| county_capacity.parquet | 256 | `f1d4fdb5dd92` |
| hex_capacity.parquet | 4475 | `47a292d72b11` |
| capacity_meta.json |  | `` |

Input key `05bfdcefaf2e64a0`, code `5d30a66b6c8ae42d`, commit `2cb07db7af`, built 2026-12-30T01:24:28+00:00.
