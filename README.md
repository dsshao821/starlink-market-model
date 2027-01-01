# Starlink market model (unofficial)

[![data freshness](docs/freshness.svg)](docs/freshness.json)

**Where should Starlink sell next, and where should it hold back?** A public, reproducible model that scores US counties (and, in Washington, Georgia and California, Starlink-cell-sized hexes) on unmet demand, ability to pay, competition and likely network capacity.

> Unofficial personal project by Dan Shao, data engineer ([GitHub](https://github.com/dsshao821), [LinkedIn](https://www.linkedin.com/in/dsshao/)). Not affiliated with or endorsed by SpaceX or Starlink.
> This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

## Takeaway

Starlink's coverage can't tell you where to sell it: the FCC's broadband map lists it almost everywhere. What varies
is unmet demand, ability to pay, existing satellite use, competition and network capacity. On those, **608 counties
in 47 states are Push**, with 1.9 million households that have no terrestrial 100/20 Mbps option, led by
Matanuska-Susitna (Alaska), St. Louis (Minnesota), Benton (Arkansas), Coconino (Arizona) and Alachua (Florida). Among
competitors, fixed wireless is the one that moves counties between tiers.

The strongest demand is often where the network is likely full. **Los Angeles ranks first in the country and lands in
Hold, as do 14 of the 25 highest-scoring counties**: all 9 from Washington and all 5 from California. In the three
states with a capacity check, 79% (Washington), 88% (Georgia) and 87% (California) of the unserved homes in counties
that would otherwise be Push or Grow are in Hold counties. Starlink's own December 2026 prices point the same way in
Washington and Georgia: it offered only its Max plan at 75% and 41% of its BEAD grant locations there.

The ranking is robust: moving any weight or capacity assumption 20% either way keeps at least 24 of the top 25. The
Hold tier is not: it rests on an assumed cell capacity, and halving or doubling that assumption moves it from 117
counties to 36. [The write-up](https://dsshao821.github.io/starlink-market-model/write-up) has the full story.

**Live site:** https://dsshao821.github.io/starlink-market-model/

![Map of US counties by tier: Push, Grow, Hold (Washington, Georgia and California only) and Low priority](docs/tier-map.svg)

<sub>`make tier-map` draws this from the committed build with the site's colours.</sub>

## Status

| Milestone | State |
| --- | --- |
| 1. Data in (FCC county summaries + ACS) | done |
| 2. Speeds and v1 score | done |
| 3. Ship v1 site | done |
| 4. MCP server | done |
| 5. Competitor layer | done |
| 6. Automation | done |
| 7. Capacity model (WA, GA and CA) | done |
| 8. Polish (sensitivity, write-up, README) | done |
| Automated end-to-end rebuild | done ([how it works](docs/pipeline.md)) |

## Quick start

```bash
uv sync
cp .env.example .env          # paste your Census API key into .env
make acs                      # pull ACS county tables -> data/processed/acs_county.parquet
make fetch-fcc-summaries      # the three nationwide FCC files, via the FCC API (FCC_USERNAME and FCC_API_TOKEN in .env)
make fcc-profile              # print the label values in the FCC files; set them in config/weights.yaml
make county                   # build data/processed/county_base.parquet
make starlink-check           # how much does Starlink coverage vary by county?
make diagnose                 # list unmatched counties and the lowest Starlink coverage
make ookla                    # download Ookla fixed tiles (~360 MB, once) and keep the US ones
make ookla-county             # assign tiles to counties -> data/processed/ookla_county.parquet
make acs-pre-starlink         # ACS 2015-2019 satellite share, before Starlink (weekend 5)
make competitors              # 100/20 by technology, providers, conversion flag -> data/processed/county_competitors.parquet
make score                    # v1 score and tiers -> data/processed/county_score_v1.parquet
make sanity                   # hard checks, then top 25, bottom 25 and counties you know
make test
make eval                     # ask the MCP server the questions in evals/mcp_eval.yaml
make sensitivity              # move each weight and assumption 20% down and up: what happens to the top 25 and tiers
make tier-map                 # redraw docs/tier-map.svg (the map at the top of this README) from the committed build
make freshness                # is the committed build on the newest FCC, ACS and Ookla releases?
make rebuild                  # after a new release: every step above from acs to eval, plus the badge
make pipeline                 # or all of it, downloads included, the way the rebuild workflow does (docs/pipeline.md)
```

Weekend 7 adds the capacity model for Washington and Georgia, and California followed (the states are
`capacity.states` in `config/weights.yaml`). It needs the FCC location files and the BEAD award
files, which `make fetch-raw` downloads (the FCC part needs `FCC_USERNAME` and `FCC_API_TOKEN` in `.env`, the same
values as the GitHub secrets; `data/raw/fcc/README.md` and `data/raw/bead/README.md` have the by-hand way):

```bash
make fetch-raw                # FCC location files for each capacity state, every fixed technology, and the BEAD files
make fcc-locations            # FCC location files -> one row per home, per state
make bead-profile             # check the BEAD files' columns, then
make bead                     # BEAD awards in the capacity states
make celestrak-latest         # copy the newest shell counts from the celestrak-snapshots branch
make capacity                 # hexes, the Hold tier and the window-closing flag
make capacity-check           # location vs county checks, Hold by state, the comparison with Starlink's prices
make site-data                # now also writes site/sources/counties/hex_capacity.csv
make territory-list STATE=WA TIER=Push   # a CRM-shaped territory list as CSV (also REGION=, LEVEL=hex)
```

**Adding a state** is a config change: add its code to `capacity.states`, then fetch and load only that state
(files already downloaded are skipped) and rerun the steps after it. For California:

```bash
uv run --env-file .env python -m smm.fetch_raw fcc --list   # file names and row counts, nothing downloaded
make fetch-fcc                                              # downloads only what's missing (CA)
uv run python -m smm.locations --state CA                   # writes data/processed/locations_ca.parquet
make bead capacity capacity-check site-data sensitivity tier-map test eval
```

California has 10.3 million locations and about 99 million rows across its files (one per provider and technology at
each), over four times Washington's. The ZIPs are about 1 GB and about 9 GB unzipped, and DuckDB needs scratch space
in `.tmp/`; once `locations_ca.parquet` exists, the unzipped CSVs in `data/raw/fcc/locations/CA/` can be deleted.
A test checks that the committed build covers every state in `capacity.states`, so CI fails until the rebuilt site
data is committed.

### Site

The v1 site is an [Evidence](https://github.com/evidence-dev/evidence) project in `site/`: a county map, the top 25, a page per county, the methodology and a short write-up. It needs Node 18 or newer.

```bash
make site-data                # export the score and county outlines into site/
make site-install             # once
make site-dev                 # preview at http://localhost:3000/starlink-market-model
```

`make site-data` writes `site/sources/counties/county_score.csv`, `site/sources/meta/build_info.csv` and `site/static/counties.geojson`. Commit those three files so GitHub can build the site without the pipeline. `make site-sample` writes made-up counties instead, for checking page changes; don't commit that output.

GitHub Actions builds the site on every pull request, every manual run and every push to main that changes something under `site/` or the MCP code behind the homepage's example answers (`.github/workflows/site.yml`). A push that only changes the README or the pipeline code doesn't rebuild it. Two repo variables (Settings > Secrets and variables > Actions > Variables) control publishing:

| Variable | Value | Effect |
| --- | --- | --- |
| `SITE_PUBLISH` | `true` | A run on main deploys to GitHub Pages. Anything else: build only, never publish. |
| `SITE_AUTO_DEPLOY` | `false` | A push to main does nothing. Publish by hand with Actions > site > Run workflow, or `gh workflow run site.yml`. Unset or `true`: every push to main that changes `site/` builds and deploys, so a merged rebuild goes live on its own. |

Pull request builds always run, as a check.

**Live site:** https://dsshao821.github.io/starlink-market-model/

## Automation

Four GitHub Actions workflows keep the model current.

| Workflow | When | What it does |
| --- | --- | --- |
| `data-check` | 15:23 UTC on the 3rd of each month, or by hand | Checks whether the FCC, Census ACS or Ookla has published data newer than the committed build (`make freshness`), commits the result to `docs/freshness.json` and the badge above, and opens an issue labelled `data-update` with the rebuild steps when something is new. It closes the issue once the build catches up, and fails if a source can't be checked. |
| `celestrak` | 13:17 UTC every day, or by hand | Downloads CelesTrak's Starlink orbital elements once and commits counts by shell to the `celestrak-snapshots` branch: `starlink_daily.csv` (satellites at operating altitude per inclination band, one row a day) and `starlink_shells_latest.csv`. The capacity model (milestone 7) reads them. |
| `site` | Every push to main that changes `site/` | Rebuilds and redeploys the site (see Site). |
| `rebuild` | After `data-check` finds a newer release, by hand, and on pull requests that change the pipeline | Downloads every source (FCC summaries and location files through the FCC API, ACS, Ookla, BEAD, the CelesTrak snapshot), checks them against `config/contracts.yaml`, rebuilds the model one FCC release at a time, publishes each release's derived outputs and manifest to the `data-builds` branch and opens a pull request with the new site data. Run it by hand to backfill older FCC releases. Failures and stale sources open an issue labelled `pipeline-alert`. See [docs/pipeline.md](docs/pipeline.md). |

**The rebuild is automated end to end.** When the monthly check finds a new FCC, ACS or Ookla release, `rebuild` builds it on a GitHub runner and opens a pull request with the files under `site/sources/`, `site/static/counties.geojson`, `docs/` and the new release in `config/weights.yaml`, with the tier changes and any contract findings in its description. Merging it redeploys the site (when `SITE_AUTO_DEPLOY` allows). It needs two settings: a `CENSUS_API_KEY` repository secret (the Census API answers nothing without a key, so the rebuild stops before downloading anything), and Settings > Actions > General > Workflow permissions > "Allow GitHub Actions to create and approve pull requests" (without it, the rebuild opens an issue pointing to its branch instead). `make fetch-raw` then `make rebuild` still work on your own machine.

**The FCC check needs an API token.** The FCC lists its release dates only through its public data API, which needs an FCC National Broadband Map account. Add `FCC_USERNAME` and `FCC_API_TOKEN` as repository secrets (Settings > Secrets and variables > Actions). Without them the FCC shows as "not checked" (the badge says so) and the next as-of date is printed instead. The ACS and Ookla checks need no key.

**CelesTrak.** Its [usage policy](https://celestrak.org/usage-policy.php) allows one download per data update (every 2 hours), asks for CSV and says to stop at any refusal. The workflow downloads once a day with no retry, `smm.celestrak` refuses to download again within 2 hours, and any non-200 answer fails the run, so GitHub emails you. GitHub's runners share IP addresses, so a 403 can mean someone else on the same address took this update; the next day's run usually works. Only derived counts are kept.

GitHub pauses scheduled workflows in a public repo after 60 days without activity. If that happens, re-enable them under Actions.

## Ask it questions (MCP server)

A small, read-only [MCP](https://modelcontextprotocol.io) server lets Claude (or any MCP client) answer questions from the model, such as "Which Texas counties are Push tier?" or "Why is Okanogan County, WA only Low priority?". It reads the same committed files the site is built from, so it works right after cloning, with no pipeline run and no API keys.

![Claude Code answering three questions through the MCP server: Texas Push counties, why Okanogan County is Low priority, and Baltimore](docs/mcp-demo.gif)

<sub>Recorded with [VHS](https://github.com/charmbracelet/vhs) from `docs/mcp-demo.tape` (`vhs docs/mcp-demo.tape`), then trimmed: each wait for an answer is cut to one second and the typing plays at double speed. Answers vary a little between runs; the numbers come from the tools.</sub>

The site's homepage shows four example answers from three of its tools (`explain_area` twice, `competitor_view` and `what_if`), because the server doesn't run on the site. They're made at build time: `make site-examples` (run by `make site-dev`, `make site` and the site workflow) asks the real server the questions in `src/smm/site_examples.py` on the same site data the map uses, and writes `site/components/mcpExamples.json`, which isn't committed. Each county question names the tier it expects, and the build and tests stop if a rebuild moves that county.

| Tool | Input | Returns |
| --- | --- | --- |
| `top_markets` | state, tier, n, conversion_target (all optional) | ranked counties with score and a one-line reason, plus how many match |
| `explain_area` | county FIPS or name (`06037`, `Kern County, CA`) | each input's raw value, percentile, weight and how much it raised or lowered fit; market size; the tier rule it met |
| `compare_areas` | 2 to 5 counties | side by side: tier, rank, score and inputs |
| `competitor_view` | county FIPS or name | share of homes offered 100/20 by cable, fiber and fixed wireless; competitive pressure and how it moved fit; providers by name; the conversion-target flag and why |
| `what_if` | weights, cell ceiling, take rates, Hold share, state, n | tier counts before and after, the counties that change tier, the re-ranked top counties |
| `export_territory_list` | state or Census region, tier, level (county or hex) | a CSV shaped like a CRM territory import: id, name, priority, rank, score, addressable households, flags, rationale |
| `what_changed` | county, or state and measure (fiber, fixed wireless, cable, terrestrial), from and to release | coverage before and after, the largest gains and losses, tier moves, and a flag where a large provider stopped being reported |
| `data_freshness` | none | build date, as-of date and county counts per source |

Two resources go with them: `smm://methodology` (the site's methodology page with this build's weights) and `smm://data-dictionary`. Every tool runs a fixed, parameterized DuckDB query; there is no free-form SQL tool.

**Claude Desktop.** Install [uv](https://docs.astral.sh/uv/), clone the repo, run `uv sync` once, then add this to `claude_desktop_config.json` (Settings > Developer > Edit Config) and restart Claude Desktop:

```json
{"mcpServers": {"starlink-market-model": {"command": "uv", "args": ["--directory", "/absolute/path/to/starlink-market-model", "run", "smm-mcp"]}}}
```

If Claude Desktop can't find `uv`, put its full path (from `which uv`) in `command`.

**Claude Code.** From the repo folder: `claude mcp add starlink-market-model -- uv --directory "$PWD" run smm-mcp`

**Eval.** `evals/mcp_eval.yaml` holds 36 plain-English questions, the tool call that should answer each and what the answer must contain. `make eval` starts the server over stdio, the way Claude Desktop does, and checks every answer. GitHub Actions runs it with the unit tests on every pull request (`.github/workflows/tests.yml`). The expected numbers are from the current build, so after a rebuild, rerun `make eval` and update any number that moved for a real reason.

## Data sources

| Source | Use | License |
| --- | --- | --- |
| FCC National Broadband Map (BDC) | availability by provider and technology | US government, public |
| Census ACS 5-year (2020-2024) | income, households, internet subscriptions | public domain; Census API terms |
| Census ACS 5-year (2015-2019) | satellite subscriptions before Starlink (conversion-target flag) | public domain; Census API terms |
| Ookla open data, fixed tiles (2026 Q3) | median download per county | CC BY-NC-SA 4.0 |
| Census cartographic county boundaries (2021, 1:500k) | assigning Ookla tiles to counties | public domain |
| CelesTrak GP data (daily, from milestone 6) | Starlink satellites by orbital shell | free; [usage policy](https://celestrak.org/usage-policy.php) |
| FCC location-level availability files, WA, GA and CA (milestone 7) | homes with and without terrestrial 100/20, by H3 hex | US government, public; location ids come from the CostQuest Fabric and stay on your machine |
| [BroadbandExpanded BEAD final proposal data](https://broadbandexpanded.com/funding/beadfinalproposaldata) (ACLP at New York Law School), compiled from state BEAD final proposals (milestone 7) | BEAD awards by location, technology and awardee | free with attribution; not a substitute for the states' own data |
| Hasan, [A National View into Starlink's Evolving Pricing and Affordability](https://arxiv.org/abs/2611.34050), arXiv 2611.34050 v2, Dec 2026 | validation only: share of Starlink's BEAD locations with Max-only or surcharged prices | cited figures only |

## Method, assumptions and limits

Every weight and threshold lives in `config/weights.yaml`.

### v1 county score

Each input becomes a percentile rank across counties (0 to 1), so units don't matter:

- **Need:** share of locations without terrestrial 100/20 Mbps (FCC), blended 70/30 with a low median Ookla fixed download across the county's tiles. Counties with fewer than 30 Ookla tests use the FCC input alone.
- **Ability to pay:** median household income (ACS). Below $40,000 the rank is halved, so a poor county can't score high on need alone.
- **Headroom:** a low satellite subscription share (ACS B28002). A high share means the market is already penetrated, and that share includes Viasat and HughesNet.
- **Market size:** households without terrestrial 100/20 (a count, not a share). Rural unserved households count fully and urban ones at a weight set in `score_v1.urban_weight` (0.25), because an urban gap is more often an address-level availability gap in a well-served metro than a lack of options. The urban/rural split uses the FCC Urban and Rural rows and is applied to the ACS household count. Census "urban" includes small towns of 2,500 or more, so this can discount a small-town county too. `make sanity` prints how the ranking moves at weights 0.1, 0.25, 0.5 and 1.0.

- **Competition** (weekend 5): low competitive pressure. Pressure is the share of homes offered 100/20 by cable, plus the share offered it by fiber, plus 1.5 times the share offered it by fixed wireless (FCC geography summary, one row per technology): roughly how many terrestrial 100/20 options a home has, with fixed wireless counted extra because it sells to the same exurban and rural homes Starlink does. The least contested county ranks highest.

Fit is the weighted geometric mean of need (0.45), ability to pay (0.30), headroom (0.25) and competition (0.15). The weights are relative, so in effect they are 39%, 26%, 22% and 13%. One strong input can't hide a weak one, and ranks are floored at 0.01 so a single zero can't erase a county. **Score = market size x fit.**

### Competitor layer (weekend 5)

`make competitors` reads only the three FCC files from weekend 1 plus an older ACS pull:

- **100/20 by technology** comes from the geography summary's per-technology rows. The row names change between FCC releases; `make fcc-profile` checks the ones in `competition.technology_labels`.
- **Providers by name** come from the FCC provider summary (each provider's share of a county's homes) and the provider list. That file has no speed or technology split, so provider counts are at any speed, and a provider with several FCC ids under one name counts once. T-Mobile, Verizon and AT&T are marked as wireless carriers, though Verizon and AT&T also sell wired service. Provider by technology at 100/20 needs the location-level files, which the plan brings in for a few states in milestone 7.
- **Conversion target** is a flag, not part of the score: a county whose satellite subscription share in ACS 2015-2019 is in the top quarter, and where fewer than half of homes can get cable or fiber at 100/20. That ACS period ends before Starlink's public beta (October 2020), so its satellite share is Viasat, HughesNet and similar, the easiest customers to switch. Some of them may have switched already; `competitor_view` shows the satellite share then and now.

Tiers: **Low priority** for counties whose income is under $40,000 (low ability to pay, as the plan defines it). Of the rest, **Push** = score in the top quarter and fit in the top half (so a big market can't carry a weak fit). **Grow** = score in the top half with fit out of the bottom quarter, or fit in the top quarter at any size (the plan's "good fit, but smaller market"). Everything else is Low priority. Score tracks market size closely, so a big metro with good service but many unserved households in total (Los Angeles) can still rank high, and a small, poorly served rural county with a strong fit still reaches Grow. **Hold** needs the capacity model (milestone 7), so no county is Hold in v1.

Ookla tiles (about 610 m square) go to the county that contains their centre point. Speedtest data measures all fixed internet in a tile, not Starlink, and tests cluster where people test, which is why it is only 30% of need.

### Capacity model (weekend 7; Washington, Georgia and California)

Starlink sells nearly everywhere, but a satellite beam can serve only so many homes, so where demand is strong the
network may already be full. That is the **Hold** tier: strong demand in an area that is likely congested.
Starlink publishes no cell capacity, so every number here is an assumption in `config/weights.yaml` (`capacity`),
and the MCP `what_if` tool and `make capacity-check` show how far Hold moves when you change them.

- **Hexes.** Each home in the FCC location files carries an H3 resolution-8 hex. Homes are rolled up to resolution 5
  (about 253 km2), the plan's guess at a Starlink cell, and split by county where a hex crosses a county line. A
  home is unserved when no terrestrial provider offers it residential 100/20 Mbps with low latency (the BEAD
  definition; `require_low_latency` turns the latency part off). Hexes on a state border count only that state's
  homes.
- **Demand** per hex = unserved homes x 20% + served homes x 1% (assumed take rates).
- **City homes count at full weight.** The capacity check counts every unserved home the same, while the score
  counts urban unserved homes at 0.25 (`score_v1.urban_weight`). The location files carry no urban or rural mark,
  so the two don't match. A rough estimate using county-level urban shares leaves Washington at 16 Hold counties
  and moves Georgia from 51 to 47. It hasn't been made for California, where city homes matter most. There, the
  five top-25 counties stay Hold even with a zero take rate for served homes.
- **Ceiling** per hex = 114 subscribers x latitude factor x area scale. 114 households per cell at 100/20 is the
  Fiber Broadband Association's estimate for the 2024 fleet, from an industry with a reason to lowball it. The
  latitude factor is how many Starlink satellites pass over the hex's latitude relative to 38 N, from the daily
  CelesTrak shell counts: satellites linger near the latitude of their orbit's inclination, so the 53 degree shells
  put more satellites over Washington than over Georgia. A dish can use satellites up to about 8.5 degrees of
  latitude away (550 km up, 25 degrees above the horizon), so the density is averaged over that band.
- **Hold.** A hex is over the ceiling when its demand is higher. A Push or Grow county becomes Hold when at least half
  of its unserved homes are in hexes over the ceiling. Low priority stays Low priority. Hex-level territories
  (`export_territory_list` with level hex) let you sell the hexes that aren't full inside a Hold county.
- **Window closing** (a flag, not in the score): BEAD awards for fiber, cable or fixed wireless cover at least 25% of
  a county's unserved homes, so new terrestrial service is coming in the next few years. Sell now, expect churn.
  BEAD awards to Starlink and Amazon Leo are counted separately. Only awards at homes the FCC map lists without
  terrestrial 100/20 count: states set BEAD eligibility on earlier maps, and by default BEAD didn't count unlicensed
  fixed wireless as service, which this model does. So some awarded homes count as served here, and counting every
  award against the unserved homes could pass 100%.

**Validation: what the comparison with Starlink's prices can and can't show.** Hasan (arXiv 2611.34050) priced
Starlink at about 166,000 H3 resolution-6 cells in October to December 2026. By December, outside Alaska, Starlink
had replaced sold-out areas and surcharges with offering only its Max plan where the network is busy. Among the
locations where Starlink is slated for BEAD awards, 75.3% in Washington (28,339 locations) and 40.6% in Georgia
(12,844) were Max-only or surcharged, and 78.8% and 72.2% had some price constraint. `make capacity-check` puts the
share of Starlink's BEAD award locations that fall in hexes over the ceiling next to those numbers, and next to the
share of all unserved homes in those hexes. The paper's state table has no California row, so California has no
price comparison: 52% of Starlink's BEAD award locations there are in hexes over the ceiling.

- It can show whether the model's assumptions put roughly as much of each state's Starlink BEAD footprint in
  congested cells as Starlink's own pricing does, and whether the two states differ in the same direction.
- It can't show that the model picks the same places. The paper publishes no cell-level data, so only state totals
  can be compared, and two maps can agree on a share while disagreeing on every cell.
- It can't validate the ceiling. Max-only pricing is Starlink's commercial choice, which the paper says isn't a
  direct observation of capacity and isn't explained by satellite visibility alone. Matching the share by tuning
  the ceiling would be fitting one number to one number, so the default ceiling stays the published estimate.
- The BEAD locations are a biased sample: unserved, mostly rural homes, which is where the model's demand is.
- The paper's cells (resolution 6, about 36 km2) are smaller than this model's (resolution 5). Set
  `capacity.h3_resolution: 6` to try theirs; the ceiling is scaled by area so it stays per res-5 cell.

### How robust is it (weekend 8)

`make sensitivity` moves each fit weight, the urban weight and each capacity assumption 20% down and up, one at a
time, then all of them at once in 200 random draws (seeded, so a rerun gives the same answer). It works from the
committed build with the same recompute as the MCP `what_if` tool, and writes `site/sources/meta/sensitivity.csv` and
`sensitivity_top.csv`, which the site's methodology and write-up pages show. The build has Push 607, Grow 973, Hold 87
when recomputed from the published, rounded percentiles; one county (Alcona, MI) sits on a cutoff and lands one tier
off, so every scenario is compared with the recomputed build.

| Moved 20% down / up | Top 25 kept | Counties changing tier | Hold counties |
| --- | --- | --- | --- |
| Need weight | 25 / 24 | 116 / 107 | 85 / 84 |
| Ability to pay weight | 24 / 24 | 105 / 98 | 86 / 86 |
| Headroom weight | 24 / 25 | 115 / 108 | 87 / 86 |
| Competition weight | 25 / 25 | 62 / 48 | 86 / 87 |
| Urban weight | 25 / 25 | 17 / 14 | 86 / 87 |
| Cell capacity | 25 / 25 | 15 / 13 | 102 / 74 |
| Take rate, homes without 100/20 | 25 / 25 | 11 / 5 | 76 / 92 |
| Take rate, homes with 100/20 | 25 / 25 | 5 / 3 | 82 / 90 |
| Hold rule (share of unserved homes in full cells) | 25 / 25 | 8 / 11 | 95 / 76 |
| All at once, 200 random draws | median 25, fewest 22 | median 108 | median 83 |

- **What holds:** the top 25. No single change keeps fewer than 24, and Los Angeles stays first in every scenario
  and every draw. A single weight moves at most 116 counties (3.6%) to another tier.
- **What doesn't:** Hawaii County (rank 25) falls out of the top 25 in 4 of the 18 single changes and 87 of the 200
  draws. Maricopa (AZ), Marion (FL) and Skagit (WA) fall out in a few draws. Hold moves from 74 to 102 counties across
  a 20% change in the capacity assumptions, and from 117 to 36 when the cell capacity is halved or doubled, so treat
  its size as a scenario.
- **Why the top 25 holds:** score is market size times fit, and no fit weight changes market size. So the top 25
  shows where the unserved homes are more than it tests the weights. Tiers, which need fit as well as size, move more.

### Known data issues

- **Connecticut geography.** ACS 2020-2024 reports Connecticut as 9 planning regions, but the FCC still uses the 8 old counties. `make acs` pulls Connecticut at town level and rolls the towns up to the old counties with the Census crosswalk in `data/reference/`. Counts are summed and the ingest stops if households don't add up. Median income is the household-weighted average of town medians, so it is an approximation for those 8 counties.
- **Three counties with ~1% Starlink coverage.** In the FCC provider summary, Starlink shows 0.97% in Beaver County, PA (42007), 1.28% in Westmoreland County, PA (42129) and 1.51% in Cecil County, MD (24015). These are not a scaling error: the file uses a 0-1 scale and the raw and scaled values match. They are outliers, since the next lowest county is Los Alamos, NM at 72.9%, and their neighbours (Allegheny, Washington, Harford) are at about 99.9%. Likely a reporting quirk in the FCC data, such as a partial filing, but unconfirmed. With 3 of 3,232 counties affected, the conclusion that Starlink coverage barely varies is unchanged. They are left as reported rather than corrected.
- **Chugach and Copper River, Alaska.** These were split from Valdez-Cordova in 2019, so ACS 2015-2019 has no row for them and their conversion-target flag is unknown.
- **Territories.** 11 FCC rows (American Samoa, Guam, Northern Mariana Islands, US Virgin Islands) have no ACS row because ACS county data covers only the states, DC and Puerto Rico. They are outside the model.

## Build log: what each weekend found

**Weekend 1 (data in).** Where Starlink is available can't tell you where to sell it, because the FCC's broadband map lists it almost everywhere. In at least 9 of 10 US counties, Starlink's listed residential coverage rounds to 100%. Only 3 of 3,232 counties fall below 70%, at about 1% each, and why is still unconfirmed (see Known data issues). So coverage stays out of the score. The v1 model ranks counties on what does vary: unmet demand, ability to pay and headroom (how little satellite service is already in use).

**Weekend 2 (v1 score).** Ranking by unserved households alone let big, well-served metros lead: at full weight, 18 of the top 25 counties were already at least 94% served by terrestrial 100/20, and Los Angeles ranked first. Its gap appears to be mostly scattered urban addresses, not a lack of options. So urban unserved households now count at 0.25 of a rural one. At that weight, 9 of the top 25 are 94%+ served. Los Angeles still ranks first (score 15,551, ahead of Matanuska-Susitna at 11,555), because its gap is so large. The weight was not tuned to move it. `make sanity` prints how the ranking moves with the weight:

| Urban weight | Los Angeles rank | Top-25 counties 94%+ served |
| --- | --- | --- |
| 0.1 | 3 | 8 |
| 0.25 (default) | 1 | 9 |
| 0.5 | 1 | 15 |
| 1.0 (no discount) | 1 | 18 |

v1 tiers: Push 657 counties, Grow 988, Low priority 1,575. The Hold tier waits for the capacity model (milestone 7).

**Weekend 4 (MCP server).** The model can now be asked questions in plain English through a read-only MCP server, and every answer comes from fixed queries over the same committed files the site uses. Testing it against real questions found a quiet failure that unit tests on clean inputs missed: six independent cities (Baltimore, Richmond, St. Louis, Fairfax, Franklin and Roanoke) share a name with a county, and asking for just "Baltimore, MD" returned the county without saying a city existed. The server now asks which one is meant. The lesson is to check the model's answers against questions a person would actually ask, which is why 17 of them now run in CI on every pull request. The explanations also read their tier cutoffs from the build, so the text can't drift from the data if a threshold changes.

**Weekend 5 (competitor layer).** Competition is now a fourth fit input: fewer cable, fiber and fixed wireless 100/20 options per home scores higher. It moved about 300 counties (about 10%) between tiers, almost all to a neighbouring tier, and left 23 of the top 25 in place, with Los Angeles still first. Fixed wireless drives most of it. Counties that dropped a tier have fixed wireless 100/20 for a median of 67 to 82% of homes, and counties that rose a tier for 22 to 28%. Competition and need are related (correlation 0.65 between their percentiles) but not the same. Tiers now: Push 657, Grow 1,010, Low priority 1,553.

A separate flag marks 165 counties as conversion targets: their satellite share in 2015-2019, before Starlink sold to consumers, was in the top quarter, and fewer than half of homes can get cable or fiber at 100/20. In 114 of them the satellite share has grown less than 30% since then, or fallen, so much of that satellite base may still be Viasat or HughesNet (the survey can't tell which satellite). Okanogan County, WA is the other kind: its satellite share went from 13.7% to 25.3%, which is likely Starlink already selling there, and that high share is what keeps it Low priority on headroom.

**Weekend 7 (capacity model, Washington and Georgia).** With the assumed cell capacity (114 subscribers per
res-5 hex, scaled by latitude) and take rates (20% of unserved homes, 1% of served), 67 counties move from Push or
Grow to **Hold**: 16 of Washington's 32 and 51 of Georgia's 63. In Washington they are the Puget Sound and I-5
counties (Clark, Pierce, Snohomish, King, Kitsap and others) plus Spokane, where tens of thousands of homes without
terrestrial 100/20 share a few cells. In Georgia the north is fullest: 82% of the unserved homes between 34 and 35 N
sit in hexes over the ceiling, against 36% between 31 and 32 N. That north-south split matches the restricted band
Hasan (arXiv 2611.34050) found in Starlink's December prices. Against the same paper, 71% of Starlink's BEAD award
locations in Washington and 51% in Georgia fall in hexes over the ceiling, where Starlink offered only its Max plan
at 75% and 41%. The base rates matter here: hexes over the ceiling hold 62% of all unserved homes in Washington and
64% in Georgia, so Washington's award locations are more likely than average to be in one, and Georgia's less
likely. Both put Washington higher, but that is a comparison of two state totals, not of places. Hold is
very sensitive to the assumed capacity: at 228 subscribers per cell it covers 26 counties, at 57 it covers 86. 140
counties are window closing: BEAD will bring fiber, cable or fixed wireless to a quarter or more of their unserved
homes (this count was too high; see the 29 December fix below). Tiers now: Push 624, Grow 976, Hold 67, Low
priority 1,553.

**California joins the capacity check (28 December 2026).** 272 of California's 1,406 hexes are over the ceiling and
hold 73% of its unserved homes, so 20 of its 58 counties are Hold, including Los Angeles, Orange, Riverside, San
Diego and San Bernardino. Tiers now: Push 608, Grow 972, Hold 87, Low priority 1,553.

**The BEAD share could pass 100% (fixed 29 December 2026).** Window closing divided every terrestrial BEAD award in a
county by the homes the June 2026 FCC map lists without terrestrial 100/20, so Spokane read 142% and 77 of 253
counties passed 100%. States set BEAD eligibility on earlier maps and their own challenge processes, and the June 2026
map already lists terrestrial 100/20 at many awarded homes: 31% in Washington (36,819 of 117,938), 49% in Georgia
(50,001 of 101,044) and 72% in California (138,939 of 192,363). Now only awards at homes the map lists as unserved
count, a share over 100% stops the build, and window closing drops from 183 counties to 141. It isn't in the score, so
no tier moved. Part of the 55% overall is a difference in definitions: by default BEAD didn't count unlicensed fixed
wireless as service (from June 2025 those providers could ask states to drop the homes they serve), and this model
does. `make bead-ulfw` shows the share both ways (run 30 December 2026). Of the awarded homes the map lists as served,
40,846 of California's 138,939 (29%), 15,713 of Washington's 36,819 (43%) and 4 of Georgia's 50,001 are served only by
unlicensed fixed wireless (or "other" technology). Counting all such homes as unserved, awarded or not, moves
California's share from 18% to 23% and its window-closing counties from 23 to 31; Washington stays at 41% and 26
counties, and Georgia at 39% and 92. That is 149 window-closing counties instead of 141. Single counties move much
more, in both directions (Colusa, CA goes from 1% to 46%). The site keeps the model's definition. The rest of the gap
isn't explained yet: some homes may have been built out since eligibility was set.

## Attribution

BEAD award data: [BroadbandExpanded](https://broadbandexpanded.com/funding/beadfinalproposaldata), a project of the
ACLP at New York Law School, compiled from state BEAD final proposals. It is not a substitute for the states' own data.

Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps was accessed on 13 December 2026 from [AWS](https://aws.amazon.com/marketplace/pp/prodview-breawk6ljkovm#resources). Based on this project's analysis of Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps for Q3 2026. Ookla trademarks used under license and reprinted with permission. Ookla data is licensed [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/); tables derived from it in this repo (`ookla_county`, `county_score_v1`, the site's `county_score.csv` and `sensitivity*.csv`, and `docs/tier-map.svg`) are shared under the same license and for noncommercial use.

## License

Code is under the [MIT License](LICENSE). Data derived from Ookla, including the site's `county_score.csv` and the scores shown on the site, is under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) for noncommercial use only. See [DATA_LICENSE.md](DATA_LICENSE.md).

## What I'd do with internal data

Public data gets to a sensible shortlist. Starlink's own data would decide it:

- **Orders, cancellations and churn** by county or cell would replace the demand proxy (unserved homes times fit)
  with real conversion, and the weights could be fitted to it instead of chosen.
- **Cell capacity and use**, and where the Max-only offer or a waitlist is switched on, would make Hold a
  measurement, place by place, and show where new launches free up room to sell.
- **Install and shipping lead times** and **conversion by sales channel** (online, retail, partners) would show where
  demand already outruns supply and which channel to push where.
- **CRM territories and win/loss notes** would test whether fixed wireless really is the rival the model says, and
  would let the territory export go straight into territory planning, with a hold-out of counties to measure lift.
