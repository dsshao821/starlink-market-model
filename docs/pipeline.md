# The automated rebuild

Every step from the source downloads to the site data runs in GitHub Actions, one FCC release at a time.
The code is `src/smm/pipeline.py`, the workflow `.github/workflows/rebuild.yml` and the data contracts
`config/contracts.yaml`.

```mermaid
flowchart LR
    dc[data-check<br/>monthly] -->|newer FCC, ACS<br/>or Ookla release| decide
    manual[Run workflow<br/>release / backfill] --> decide
    pr[Pull request<br/>touching the pipeline] --> decide
    decide -->|one job per release| fetch
    subgraph build [build: one runner per release]
        fetch[Download<br/>FCC API, Census API,<br/>Ookla S3, BEAD, CelesTrak branch] --> hash[Hash inputs<br/>skip if unchanged]
        hash --> contracts[Contracts and<br/>schema drift]
        contracts --> steps[Same modules as<br/>make rebuild]
        steps --> quality[Output checks<br/>county count, tier swings,<br/>BEAD share at most 100%]
        quality --> out[Partition:<br/>allowlisted outputs,<br/>manifest.json, report.md]
    end
    out --> publish[data-builds branch<br/>releases/release=as-of/]
    out --> propose[Pull request to main<br/>site data + weights.yaml]
    contracts -. error .-> alert[pipeline-alert issue<br/>+ GitHub email]
    steps -. error .-> alert
    quality -. error .-> alert
```

## Runs

| Run | What it builds | Where it goes |
| --- | --- | --- |
| After data-check finds a newer release | `latest`: the newest FCC as-of date, ACS vintage and Ookla quarter, with the capacity model for `capacity.states` | Partition on `data-builds`, and a pull request to main with the site data, `config/weights.yaml` and the tier changes |
| Actions > rebuild > Run workflow | `latest`, `config` (the committed release again) or none, plus any older releases listed under `backfill` | Partitions on `data-builds`; a pull request for `latest` only |
| A pull request that changes the pipeline | `config`, as a reproducibility check | A comment on the pull request; nothing is published |

The workflow needs three repository secrets: `FCC_USERNAME` and `FCC_API_TOKEN` (the FCC's public data API) and
`CENSUS_API_KEY` (the Census API answers nothing without a key). A run checks for them before downloading anything.

Locally: `make pipeline-plan RELEASE=latest` lists the files the FCC has for a release, `make pipeline` rebuilds the
committed release into `build/`, and `make backfill RELEASE=2025-12-31` builds one older release.

## Partitions

A partition is one FCC release, because that is the input whose releases matter most and whose schema changes.
Each run builds in `build/release=<as-of>/` with its own `raw/fcc/` and `processed/` folders and an
`overlay.yaml` holding the release's `fcc.as_of`, `acs.vintage` and `ookla` quarter. The steps are the same
modules `make rebuild` runs: `smm.paths` points them at the release's folders and settings through three
environment variables (`SMM_RAW_FCC`, `SMM_PROCESSED`, `SMM_CONFIG_OVERLAY`), so there is one code path, not a
second pipeline.

The finished partition goes to the `data-builds` branch as `releases/release=<as-of>/`:

- `manifest.json`: sources, every input file with its size and sha256, each source's schema fingerprint
  (columns and inferred types, row count), every step with its result and time, contract and quality findings,
  every output with rows, columns and a content hash, tier counts, and the commit and code version.
- `report.md`: the same, for people. It is also the pull request body and the run summary.
- The derived outputs in `PUBLISH` (`smm.pipeline`): county inputs, score and tiers, competitors, providers,
  Ookla county speeds, and for the release with the capacity model, hex and county capacity.

`index.csv` on that branch has one row per release, so the tiers can be compared over time.

## Idempotency

Before building, the run hashes its inputs (every downloaded file, and the CelesTrak shell counts when the
capacity model runs), the effective settings and the code (git
tree hashes of `src/`, `sql/` and `config/`). When that key matches the published partition's, the run stops
with status `unchanged`; `force` rebuilds it. Publishing replaces the partition folder whole in one commit, so
a rerun never leaves files from two builds side by side, and git history keeps every earlier build. Output
content hashes are taken over the rows in a fixed order, so the same data hashes the same whichever run wrote
it.

A `latest` build is never skipped while `config/weights.yaml` on main doesn't name its releases, so a pull
request that failed to open, or was closed, is proposed again by the next run. If one is still open, the new
build is added to it as a comment naming the new branch.

A newer ACS or Ookla release with the same FCC release rebuilds that FCC release's partition in place: the
manifest records which ACS and Ookla it used.

## Data contracts and schema drift

`config/contracts.yaml` lists, for each raw source, the columns the pipeline reads, the label values
`config/weights.yaml` filters on (a renamed technology label would otherwise filter every row out without an
error) and a minimum row count. Each run also compares every source's columns and types with the previous
build's fingerprint (the same release's, else the newest earlier one):

| Finding | Level | Effect |
| --- | --- | --- |
| Required column missing, configured label missing, file missing or too short | error | Stops before building; alert |
| Column the previous release had is gone (not one the pipeline reads) | warning | Builds; listed in the report |
| A required column's inferred type changed | warning | Builds; listed in the report |
| New column, or a type change elsewhere | notice | Builds; listed in the report |

When the FCC renames something, the alert names the values it found, so the fix is usually one line in
`config/weights.yaml`. ACS and BEAD check themselves (`smm.ingest_acs` compares each variable's label with
the Census API; `smm.bead` finds its columns from a list of candidates).

After the build, output checks compare with the previous build: the county count (an error outside
3,000-3,300, a warning past 10 counties' change), each tier's count (a warning past a 25% swing) and each
capacity state's residential locations (a warning past 20%). A county whose terrestrial BEAD awards cover more
than 100% of its unserved homes is an error: it means awards at homes the FCC map lists as served were counted.
`smm.sanity_v1`'s hard checks also stop the run.

## Alerts

| What | Where |
| --- | --- |
| A broken contract, a failed step, an output check error | The run fails; an issue labelled `pipeline-alert` ("The automated rebuild failed") opens or gets a comment with the error, the findings and the step times. A later successful run closes it. GitHub also emails the repo owner about failed runs. |
| A source that stopped publishing: an FCC release over 14 months old, an overdue ACS vintage, Ookla tiles over 6 months old, no CelesTrak snapshot for 3 days, or a source the monthly check couldn't reach | The issue "A data source looks stale" (`pipeline-alert`), updated each run, closed once every source is publishing again |
| A newer release built fine but Actions may not open pull requests | The issue "Automated rebuild ready" with the branch name |

## Backfill

Older FCC releases build the county layer only: score, tiers, competitors and providers. ACS and Ookla are
the releases that were out on each as-of date (ACS vintage Y comes out in December of Y+1; Ookla is the
quarter the date falls in). The capacity model is left out because there is no CelesTrak snapshot from those
dates and BEAD awards came later. Older FCC releases may also have different columns: that is what the
contracts are for, and the alert says which release broke which column. A backfill of a release that is already
published with the capacity model stops with an error instead of replacing it.

## What changed between releases

`site/sources/counties/county_history.csv` holds each release's county coverage (100/20 by technology) and tier
before the capacity check. The MCP tool `what_changed` reads it, along with
`county_provider_history.csv` (terrestrial providers per county), from which it flags counties where a large provider
stopped being reported. A `latest` or `config` rebuild adds or replaces
its own release (`smm.history`). After a backfill, add the older releases from a data-builds checkout and commit
the file:

```
git worktree add --detach builds origin/data-builds
make history BUILDS=builds
```

## Disk, time and cost

- GitHub-hosted runners are free for public repositories. A run first deletes preinstalled toolchains the
  build doesn't need, which left 112 GB free on the first real runs (December 2026). With `--lean` the location ZIPs are deleted once unzipped
  and the location CSVs once `smm.locations` has written its parquet, so the peak is the unzipped location
  files of the capacity states. WA and GA download as 0.6 GB of ZIPs; California adds about 1 GB zipped and
  9 GB unzipped, so all three together stay far under the free space.
- Releases build one at a time (`max-parallel: 1`) because they share one FCC API token, and the downloader
  already waits between calls. A job's limit is set to 5.5 hours.

## What never leaves the runner

FCC location ids come from the Location Fabric, licensed through CostQuest. The raw FCC files and anything
keyed by location (`locations_*.parquet`, `bead_locations.parquet`) are never uploaded, cached or committed.
Only the outputs in `PUBLISH` are, and `smm.pipeline.publishable` refuses any of them that has a
`location_id`, `bsl_id` or `quadkey` column. The workflow uses no `actions/cache`, because pull requests from
forks can read a repository's caches.
