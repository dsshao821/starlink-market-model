---
title: Methodology
---

```sql info
-- capacity_states is stored as state codes separated by spaces, e.g. 'WA GA CA';
-- capacity_states_text reads 'WA and GA' for two states, 'WA, GA and CA' for three or more
with b as (select *, string_split(capacity_states, ' ') as st from meta.build_info)
select * exclude (st),
    case when len(st) <= 1 then capacity_states
        else array_to_string(st[1:len(st) - 1], ', ') || ' and ' || st[len(st)] end as capacity_states_text
from b
```

```sql sensitivity
select input, change, scenario_value, top_kept, top_kept_min, coalesce(top_dropped, '') as top_dropped,
       tier_changes, tier_change_share, push, grow, hold
from meta.sensitivity
```

```sql robust
select
    min(top_kept) filter (where "group" <> 'All at once')                        as single_min_kept,
    max(top_kept_min) filter (where "group" = 'All at once')                     as joint_min_kept,
    max(tier_change_share) filter (where "group" in ('Fit weight', 'Market size')) as max_tier_change_share,
    min(hold) filter (where "group" = 'Capacity assumption')                     as hold_min,
    max(hold) filter (where "group" = 'Capacity assumption')                     as hold_max
from meta.sensitivity
```

The model ranks US counties on five things that vary from place to place: unmet demand, ability to pay, headroom, competition and market size. Every weight and threshold lives in one config file, [`config/weights.yaml`](https://github.com/dsshao821/starlink-market-model/blob/main/config/weights.yaml), and the whole pipeline reruns from public data with a handful of `make` commands.

## Why coverage isn't in the score

The FCC's National Broadband Map lists Starlink as available almost everywhere. In at least 9 of 10 counties, its listed residential coverage rounds to 100%, and only 3 counties fall below 70%. A variable that barely varies can't tell one county from another, so the model leaves coverage out and ranks counties on what does vary.

## The inputs

Each input becomes a percentile rank across counties, from 0 (lowest) to 1 (highest), so units don't matter.

- **Need (weight <Value data={info} column=w_need />):** the share of locations without terrestrial 100/20 Mbps service (wired or fixed wireless) in the FCC data, blended 70/30 with a low median Ookla fixed download across the county's tiles. Counties with fewer than 30 Ookla tests use the FCC input alone.
- **Ability to pay (weight <Value data={info} column=w_ability />):** median household income from the Census ACS. Below <Value data={info} column=income_floor fmt=usd0 /> the rank is halved, so a poor county can't score high on need alone.
- **Headroom (weight <Value data={info} column=w_headroom />):** a low satellite subscription share in the ACS. A high share means the market is already penetrated. It includes Viasat and HughesNet, not only Starlink.
- **Competition (weight <Value data={info} column=w_competition />):** low competitive pressure. Pressure is the share of homes offered 100/20 Mbps by cable, plus the share offered it by fiber, plus <Value data={info} column=fixed_wireless_weight /> times the share offered it by fixed wireless: roughly how many terrestrial 100/20 options a home has. Fixed wireless counts extra because it sells to the same exurban and rural homes Starlink does. The least contested county ranks highest.
- **Market size:** households without terrestrial 100/20 (a count, not a share). Rural households count fully and urban ones at <Value data={info} column=urban_weight />, because an urban gap is more often scattered addresses in a well-served metro than a lack of options. Census "urban" includes towns of 2,500 or more, so this can discount a small-town county too.

**Fit** is the weighted geometric mean of need, ability to pay, headroom and competition, so one strong input can't hide a weak one. The weights are relative: each counts for its share of their total. Ranks are floored at 0.01 so a single zero can't erase a county. **Score = market size × fit.**

## Tiers

- **Low priority:** median income under <Value data={info} column=income_floor fmt=usd0 />, whatever the rest says.
- **Push:** score in the top quarter and fit in the top half, so a big market can't carry a weak fit.
- **Grow:** score in the top half with fit out of the bottom quarter, or fit in the top quarter at any size (a good fit in a smaller market).
- **Low priority:** everything else.
- **Hold** (modelled in <Value data={info} column=capacity_states_text /> only): a county that would be Push or Grow, but where at least <Value data={info} column=hold_min_share fmt=pct0 /> of its homes without terrestrial 100/20 are in hexes over the assumed cell capacity. See the capacity check below.

Score tracks market size closely. That is why a big metro with good service but many unserved households in total, such as Los Angeles, can still rank high, and why Grow also needs fit.

## Capacity check (Washington, Georgia and California)

Starlink is offered almost everywhere, but a satellite beam can only serve so many homes. Starlink publishes no cell capacity, so this check is a scenario built on stated assumptions, not a measurement.

- **Hexes.** Every home in the FCC's location-level files is placed in an H3 hexagon of about 253 km² (resolution <Value data={info} column=h3_resolution />), roughly the size of a Starlink cell. A home is unserved when no terrestrial provider offers it 100/20 Mbps with low latency.
- **Demand** in a hex is the unserved homes × <Value data={info} column=take_rate_unserved fmt=pct0 /> plus the served homes × <Value data={info} column=take_rate_served fmt=pct0 /> (assumed take rates).
- **Capacity** in a hex is <Value data={info} column=ceiling_subscribers_per_cell /> subscribers (a 2024 estimate by the Fiber Broadband Association, an industry with a reason to lowball it), scaled by how many Starlink satellites pass over that latitude compared with <Value data={info} column=ceiling_reference_latitude />° N. The satellite counts come from CelesTrak (snapshot <Value data={info} column=celestrak_snapshot />): satellites linger near the latitude of their orbit's tilt, so more pass over Washington than over Georgia.
- **Window closing** is a flag, not part of the score: BEAD grants will bring fiber, cable or fixed wireless to at least <Value data={info} column=window_closing_min_share fmt=pct0 /> of a county's unserved homes in the next few years. This build has <Value data={info} column=window_closing /> of them. Only awards at homes this FCC map lists without terrestrial 100/20 count, so the share can't pass 100%: states set BEAD eligibility on earlier maps, and by default BEAD didn't count unlicensed fixed wireless as service (this model does), so <Value data={info} column=bead_terrestrial_at_served fmt=num0 /> of the <Value data={info} column=bead_terrestrial_award_homes fmt=num0 /> terrestrial award homes already have 100/20 on this one. BEAD awards come from BroadbandExpanded's compilation of state final proposals.

Change the capacity or the take rates and the Hold counties change a lot: doubling the capacity takes Hold from 87 counties to 36. Ask the MCP server's `what_if` tool to try other numbers.

As a check, Starlink's own December 2026 prices (Hasan, arXiv 2611.34050) offered only its pricier Max plan at 75% of its BEAD grant locations in Washington and 41% in Georgia. In this model, 71% of those Washington locations and 51% of the Georgia ones sit in hexes over the assumed capacity. Both put Washington higher, but the paper shares state totals only, so this can't show that the model picks the same places. The paper gives no figure for California, where the model puts 52% of those locations in hexes over the capacity.

## How robust is it

Every weight and capacity assumption above was moved 20% down and 20% up, one at a time, and then all of them at once in 200 random draws (`make sensitivity`). Each single change keeps at least <Value data={robust} column=single_min_kept /> of the top 25 counties, and no random draw keeps fewer than <Value data={robust} column=joint_min_kept />. A change to one weight moves at most <Value data={robust} column=max_tier_change_share fmt=pct1 /> of counties to another tier. Hold is the least stable result: <Value data={robust} column=hold_min /> to <Value data={robust} column=hold_max /> counties across the capacity changes.

The top 25 holds partly because score is market size times fit, and no weight changes market size much. So the ranking says more about where the homes without good internet are than about the exact weights.

<DataTable data={sensitivity} rows=20>
    <Column id=input title="Input" />
    <Column id=change title="Change" />
    <Column id=scenario_value title="New value" />
    <Column id=top_kept title="Top 25 kept" />
    <Column id=top_dropped title="Dropped out" />
    <Column id=tier_changes title="Counties changing tier" />
    <Column id=push title="Push" />
    <Column id=grow title="Grow" />
    <Column id=hold title="Hold" />
</DataTable>

The last row is the 200 random draws: its top 25 count is the median, and the counties named dropped out of the top 25 in at least one draw.

## Competitors and conversion targets

The competitor layer uses the same FCC files as the rest of the model. The share of homes offered 100/20 by each technology comes from the FCC's county summary, which has a row per technology. Providers by name come from the FCC provider summary, which gives each provider's share of a county's homes but has no speed or technology split, so provider counts are at any speed. Each county page lists them.

A **conversion target** is a county where many households were on satellite internet before Starlink sold to consumers and few homes can get cable or fiber at 100/20: a 2015-2019 satellite share in the top quarter of counties, and cable or fiber 100/20 for under half of homes. The 2015-2019 survey ends before Starlink's public beta in October 2020, so that satellite share is Viasat, HughesNet and similar, the customers most likely to switch. It is a flag, not part of the score. This build has <Value data={info} column=conversion_targets /> of them. Some of those households may have switched already: the satellite share in the newer survey also includes Starlink.

## Limits

- **Public data only.** The model can't see Starlink's orders, churn, cell capacity or install lead times. Those would change the answer more than any tweak to the weights.
- **Self-reported availability.** The FCC map is built from what providers file, and some filings look off. Three counties (Beaver and Westmoreland in Pennsylvania, Cecil in Maryland) show about 1% Starlink coverage while their neighbours show about 99.9%. They are left as reported.
- **Speed tests.** Ookla measures all fixed internet in a tile, not Starlink, and tests cluster where people test. That is why it is only 30% of need.
- **Connecticut.** The ACS now reports Connecticut as 9 planning regions while the FCC uses the 8 old counties. Towns are rolled up to the old counties, so median income there is a household-weighted average of town medians.
- **Providers at any speed.** The provider counts include providers that sell slower service. Which provider offers 100/20 with which technology needs the FCC's location-level files, which so far are read only for the capacity check.
- **Capacity is assumed.** Hold rests on an assumed cell capacity and take rates, and only Washington, Georgia and California are modelled. Hexes on a state border count only that state's homes.
- **Counties that changed.** Chugach and Copper River in Alaska were split off in 2019, so the 2015-2019 survey has no row for them and their conversion flag is unknown.
- **Territories.** American Samoa, Guam, the Northern Mariana Islands and the US Virgin Islands have no ACS county data and are left out.

## Sources and licenses

| Source | Used for | As of | License |
| --- | --- | --- | --- |
| [FCC National Broadband Map](https://broadbandmap.fcc.gov/) | availability by technology and speed; providers by name | <Value data={info} column=fcc_as_of /> | US government, public |
| [Census ACS 5-year](https://www.census.gov/programs-surveys/acs) | households, income, internet subscriptions | <Value data={info} column=acs_vintage /> | public domain |
| [Census ACS 5-year](https://www.census.gov/programs-surveys/acs), before Starlink | satellite subscriptions for the conversion flag | <Value data={info} column=pre_starlink_acs /> | public domain |
| [Ookla open data](https://registry.opendata.aws/speedtest-global-performance/) | median fixed download per county | <Value data={info} column=ookla_quarter /> | CC BY-NC-SA 4.0 |
| FCC location-level availability files | homes with and without terrestrial 100/20 per hex (WA, GA and CA) | <Value data={info} column=fcc_as_of /> | US government, public |
| [BroadbandExpanded BEAD final proposal data](https://broadbandexpanded.com/funding/beadfinalproposaldata) | BEAD awards (window closing) | Aug 27, 2026 version | free with attribution |
| [CelesTrak](https://celestrak.org) | Starlink satellites by orbital shell | <Value data={info} column=celestrak_snapshot /> | free; usage policy |
| [Census cartographic boundaries](https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html) | county outlines | 2021 | public domain |

This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps. Based on this project's analysis of Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps for <Value data={info} column=ookla_quarter />. Ookla trademarks used under license and reprinted with permission. The county scores on this site are derived from Ookla data, so they are shared under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) for noncommercial use.

Unofficial personal project. Not affiliated with or endorsed by SpaceX or Starlink. Site built <Value data={info} column=built_on />.
