## Rebuild of FCC release 2025-06-30 (backfill): **built**

Sources: FCC as of 2025-06-30, ACS 2019-2023 5-year, Ookla 2025 Q2. No capacity model in this build.

Tiers: Low priority 1,529, Grow 1,005, Push 685, Insufficient data 2 (3,221 counties)

Every source matched its contract; no schema drift or output swings.

### Steps

| Step | Result | Seconds | Free disk (GB) |
| --- | --- | ---: | ---: |
| fetch_summaries | ok | 35.5 | 112.1 |
| fetch Ookla tiles | ok | 8.3 | 111.8 |
| hash inputs | ok | 0.4 | 111.8 |
| check contracts and schema drift | ok | 0.6 | 111.8 |
| ingest_acs | ok | 3.6 | 111.8 |
| ingest_acs | ok | 2.9 | 111.8 |
| build_county_base | ok | 1 | 111.8 |
| ingest_ookla | ok | 0.7 | 111.7 |
| ookla_county | ok | 8.7 | 111.7 |
| competitors | ok | 1.4 | 111.7 |
| score_v1 | ok | 0.2 | 111.7 |
| sanity_v1 | ok | 0.3 | 111.7 |

Free disk at the start: 112.3 GB; least during the run: 111.7 GB. Raw files checked against the contracts (unzipped): 0.5 GB.

### Inputs

| File | MB | sha256 |
| --- | ---: | --- |
| raw/fcc/geo_summary.csv | 90.5 | `f02235f5f0c5` |
| raw/fcc/provider_list.csv | 0.1 | `ec069e15489b` |
| raw/fcc/provider_summary.csv | 39.8 | `0b6cfe408846` |
| data/raw/ookla/fixed_2025q2.parquet | 374.4 | `450286e9e17c` |

### Published outputs

| File | Rows | Content hash |
| --- | ---: | --- |
| county_base.parquet | 3221 | `28b11ff344f1` |
| county_competitors.parquet | 3232 | `a66fb1de9eb2` |
| county_providers.parquet | 41520 | `6fc436e2706d` |
| ookla_county.parquet | 3219 | `69b0cb27f3e7` |
| county_score.parquet | 3221 | `c062042b6a48` |

Input key `fffb09187a223742`, code `7dcc92664a36bb8b`, commit `91ca6d68d6`, built 2026-12-31T16:08:28+00:00.
