---
title: "Write-up: where should Starlink sell next?"
---

```sql info
select * from meta.build_info
```

```sql top5
select score_rank, county_name, tier, market_hh, '/county/' || county_fips as link
from counties.county_score
where score_rank <= 5
order by score_rank
```

```sql push_summary
select
    count(*) filter (where tier = 'Push')                                        as push_counties,
    count(distinct state) filter (where tier = 'Push')                           as push_states,
    sum(unserved_hh) filter (where tier = 'Push')                                as push_unserved
from counties.county_score
```

```sql top25
select
    count(*) filter (where state = 'WA')                     as wa_top25,
    count(*) filter (where state = 'WA' and tier = 'Hold')   as wa_top25_hold,
    count(*) filter (where state = 'CA' and score_rank <= 5) as ca_top5,
    count(*) filter (where state = 'CA')                     as ca_top25,
    count(*) filter (where state = 'CA' and tier = 'Hold')   as ca_top25_hold
from counties.county_score
where score_rank <= 25
```

```sql hold_by_state
select
    state,
    count(*) filter (where tier = 'Hold')                                                         as hold_counties,
    count(*) filter (where tier_v1 in ('Push', 'Grow'))                                           as push_or_grow_before,
    sum(unserved_hh) filter (where tier = 'Hold') / sum(unserved_hh) filter (where tier_v1 in ('Push', 'Grow')) as hold_share_of_demand
from counties.county_score
where capacity_modelled
group by state
order by state desc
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

```sql fragile
select string_agg(county_name, '; ' order by build_rank) as names
from meta.sensitivity_top
where scenarios_kept < scenarios or draws_kept < draws
```

## The question

If you ran go-to-market for Starlink in the US, where would you push sales next, and where would you hold back because the network is already busy? This project answers that for every county with public data only, and shows its working: a [map](/), a page per county, the [methodology](/methodology), and a read-only MCP server that answers the same questions in plain English.

## The short answer

Sell hardest where many homes still lack a good wired or fixed wireless option, people can afford the service, few are already on satellite and few competitors offer 100/20 Mbps. That is the Push tier: <Value data={push_summary} column=push_counties fmt="#,##0" /> counties in <Value data={push_summary} column=push_states /> states, with <Value data={push_summary} column=push_unserved fmt="#,##0" /> households that have no terrestrial 100/20 option. The top five by score:

<DataTable data={top5} link=link rows=5>
    <Column id=score_rank title="Rank" />
    <Column id=county_name title="County" />
    <Column id=tier title="Tier" />
    <Column id=market_hh title="Unserved households (weighted)" fmt="#,##0" />
</DataTable>

But strong demand isn't the same as a good place to sell. In the three states where the model checks network capacity (Washington, Georgia and California), most of the best markets look full.

## Three findings

**1. Where Starlink is available tells you almost nothing.** The obvious first variable was coverage: sell where Starlink reaches. But the FCC's broadband map lists Starlink almost everywhere. In at least 9 of 10 counties its listed residential coverage rounds to 100%, and only 3 of 3,232 fall below 70%. So the question changed from "where can Starlink sell?" to "where would it win?", and coverage left the model.

**2. Fixed wireless is the competitor that matters.** Adding competition to the score moved about 300 counties (10%) to another tier, and fixed wireless drove most of it. Counties that dropped a tier have 100/20 fixed wireless for a median of 67 to 82% of homes; counties that rose, for 22 to 28%. In the exurbs and small towns where Starlink sells, the rival is often home internet from a phone carrier, not a cable line.

**3. The best demand sits in the fullest cells.** Washington has <Value data={top25} column=wa_top25 /> of the 25 highest-scoring counties in the country, and <Value data={top25} column=wa_top25_hold /> of them land in Hold: tens of thousands of homes without terrestrial 100/20 share a few satellite cells around Puget Sound, the I-5 corridor and Spokane. California is the same at the very top: <Value data={top25} column=ca_top25_hold /> of its <Value data={top25} column=ca_top25 /> counties in the top 25, Los Angeles included, are Hold. In each state with the capacity check, most of the demand in counties that would otherwise be Push or Grow is in Hold counties:

<DataTable data={hold_by_state}>
    <Column id=state title="State" />
    <Column id=hold_counties title="Hold counties" />
    <Column id=push_or_grow_before title="Push or Grow before the capacity check" />
    <Column id=hold_share_of_demand title="Share of their unserved homes in Hold counties" fmt=pct0 />
</DataTable>

In the December 2026 build, five of Washington's top nine and all five of California's stay Hold even at double the assumed capacity. That fits Starlink's own December prices, which offered only the pricier Max plan at 75% of its BEAD grant locations in Washington and 41% in Georgia (Hasan, arXiv 2611.34050), though the paper only allows a comparison of state totals. The paper gives no figure for California, so there is no price check there. The sales answer in all three states is the hexes that aren't full, which the territory export lists.

## How the score works

Every input becomes a percentile across counties. **Need** is the share of locations without terrestrial 100/20 Mbps, blended with slow Ookla speed tests. **Ability to pay** is median household income, halved below <Value data={info} column=income_floor fmt=usd0 />. **Headroom** is a low share of households already on satellite internet. **Competition** is a low number of cable, fiber and fixed wireless 100/20 options per home, with fixed wireless counted extra. Fit is their weighted geometric mean, so a county can't hide a weak input behind a strong one. Score is unserved households times fit, with urban unserved households counted at a quarter, because raw counts put big, well-served metros on top for scattered addresses rather than a lack of options. **Hold** applies in Washington, Georgia and California: a Push or Grow county where at least half of the unserved homes are in hexes whose assumed demand is over an assumed cell capacity. The [methodology](/methodology) has the details.

## How sure is it

Moving any single weight or capacity assumption by 20% either way keeps at least <Value data={robust} column=single_min_kept /> of the top 25, and moving all of them at once, in 200 random draws, never keeps fewer than <Value data={robust} column=joint_min_kept />. One weight moves at most <Value data={robust} column=max_tier_change_share fmt=pct1 /> of counties to another tier. Two results hold up less well. These counties drop out of the top 25 in at least one change: <Value data={fragile} column=names />. And Hold changes size: <Value data={robust} column=hold_min /> to <Value data={robust} column=hold_max /> counties across a 20% change in the capacity assumptions, and 36 to 117 when the assumed capacity is doubled or halved. The top 25 is stable partly because no weight changes market size much: it shows where unserved homes are more than it tests the weights.

## What's uncertain

- **Capacity is assumed.** Starlink publishes no cell capacity. Hold rests on an industry estimate and assumed take rates, covers three states, and is compared with Starlink's prices only as state totals, for two of them.
- **City homes.** The capacity check counts city homes at full weight. California's five counties in the top 25 stay Hold even if homes that already have 100/20 take no Starlink at all, but discounting urban unserved homes, as the score does, hasn't been estimated for California.
- **Provider filings.** FCC availability is self-reported, and a few counties look wrong. They are left as filed.
- **Speed tests.** Ookla covers all fixed internet, not Starlink, and tests cluster where people test, so it is only 30% of need.
- **Satellite share.** The Census counts Viasat and HughesNet with Starlink, so headroom can't tell a Starlink county from a legacy-satellite one.

## What Starlink's own data would change

Orders and churn by county would replace the demand proxy with the real thing. Cell-level capacity and use would turn Hold from a scenario into a fact, and show where new satellites free up room to sell. Knowing where the Max-only offer and waitlists are switched on would check Hold place by place, not by state totals. Install lead times and conversion by sales channel would show where demand already outruns supply. Public data gets to a sensible shortlist; internal data would decide it.

<small>Unofficial personal project, not affiliated with or endorsed by SpaceX or Starlink. Data as of <Value data={info} column=built_on />.</small>
