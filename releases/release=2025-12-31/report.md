## Rebuild of FCC release 2025-12-31 (backfill): **built**

Sources: FCC as of 2025-12-31, ACS 2020-2024 5-year, Ookla 2025 Q4. No capacity model in this build.

Tiers: Low priority 1,538, Grow 1,023, Push 659, Insufficient data 1 (3,221 counties)

Every source matched its contract; no schema drift or output swings.

### Steps

| Step | Result | Seconds | Free disk (GB) |
| --- | --- | ---: | ---: |
| fetch_summaries | ok | 35.7 | 112.0 |
| fetch Ookla tiles | ok | 5.6 | 111.6 |
| hash inputs | ok | 0.4 | 111.6 |
| check contracts and schema drift | ok | 0.7 | 111.6 |
| ingest_acs | ok | 4.3 | 111.6 |
| ingest_acs | ok | 3.5 | 111.6 |
| build_county_base | ok | 1.2 | 111.6 |
| ingest_ookla | ok | 0.7 | 111.6 |
| ookla_county | ok | 10.3 | 111.6 |
| competitors | ok | 1.7 | 111.6 |
| score_v1 | ok | 0.2 | 111.6 |
| sanity_v1 | ok | 0.4 | 111.6 |

Free disk at the start: 112.1 GB; least during the run: 111.6 GB. Raw files checked against the contracts (unzipped): 0.5 GB.

### Inputs

| File | MB | sha256 |
| --- | ---: | --- |
| raw/fcc/geo_summary.csv | 90.6 | `7205df0e5c5f` |
| raw/fcc/provider_list.csv | 0.1 | `7ec10afc9054` |
| raw/fcc/provider_summary.csv | 37.7 | `2e5cbc14082e` |
| data/raw/ookla/fixed_2025q4.parquet | 363.6 | `d145d7e7c38c` |

### Published outputs

| File | Rows | Content hash |
| --- | ---: | --- |
| county_base.parquet | 3221 | `4bf79b8a890d` |
| county_competitors.parquet | 3232 | `92101d1808ca` |
| county_providers.parquet | 41512 | `73c4ffa729e5` |
| ookla_county.parquet | 3219 | `01919ae0bf9a` |
| county_score.parquet | 3221 | `a5e6951f9591` |

Input key `3ad923886b83eef6`, code `7dcc92664a36bb8b`, commit `91ca6d68d6`, built 2026-12-31T16:11:51+00:00.
