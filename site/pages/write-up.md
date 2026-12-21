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
    sum(market_hh) filter (where tier = 'Push') / sum(market_hh)                 as push_share_of_market,
    count(*) filter (where tier = 'Push') / count(*) filter (where tier <> 'Insufficient data') as push_share_of_counties
from counties.county_score
```

```sql push_states
select state, count(*) as push_counties, sum(market_hh) as market_hh
from counties.county_score
where tier = 'Push'
group by state
order by push_counties desc, market_hh desc
limit 5
```

## The question

If you ran go-to-market for Starlink in the US, where would you push sales next, and where would you hold back? This project answers that for every county, with public data only, and shows its working.

## The short answer

Rank counties by how many households lack a good wired or fixed wireless option, then weigh that by how well each county fits: real need, enough income to pay, and room before the market is saturated with satellite service. The current top five:

<DataTable data={top5} link=link rows=5>
    <Column id=score_rank title="Rank" />
    <Column id=county_name title="County" />
    <Column id=tier title="Tier" />
    <Column id=market_hh title="Unserved households (weighted)" fmt="#,##0" />
</DataTable>

Of <Value data={info} column=scored fmt="#,##0" /> scored counties, <Value data={info} column=push fmt="#,##0" /> are Push, <Value data={info} column=grow fmt="#,##0" /> are Grow and <Value data={info} column=low_priority fmt="#,##0" /> are Low priority. The [map](/) shows them all.

## Three findings

**1. Where Starlink is available tells you almost nothing.** The obvious first variable was coverage: sell where Starlink reaches. But the FCC's broadband map lists Starlink almost everywhere. In at least 9 of 10 counties its listed residential coverage rounds to 100%, and only 3 of 3,232 fall below 70%. So the question changed from "where can Starlink sell?" to "where would it win?", and coverage left the model.

**2. Raw counts of unserved homes point at big cities, which is misleading.** Ranking by unserved households alone put Los Angeles first, and 18 of the top 25 counties were already at least 94% served by wired or fixed wireless 100/20 service. Their gaps are mostly scattered addresses inside well-served metros, not a lack of options. Counting urban unserved households at a quarter of a rural one cut that to 9 of the top 25. Los Angeles still ranked first in the December 2026 build, because its gap is so large. The weight wasn't tuned to move it, and the [methodology](/methodology) shows how the ranking moves at other weights.

**3. The opportunity is concentrated.** Push counties are <Value data={push_summary} column=push_share_of_counties fmt=pct0 /> of scored counties but hold <Value data={push_summary} column=push_share_of_market fmt=pct0 /> of the weighted unserved households, across <Value data={push_summary} column=push_states /> states. The states with the most Push counties:

<DataTable data={push_states} rows=5>
    <Column id=state title="State" />
    <Column id=push_counties title="Push counties" />
    <Column id=market_hh title="Unserved households (weighted)" fmt="#,##0" />
</DataTable>

## How the score works

Every input becomes a percentile across counties. **Need** is the share of locations without terrestrial 100/20 Mbps, blended with slow Ookla speed tests. **Ability to pay** is median household income, halved below <Value data={info} column=income_floor fmt=usd0 />. **Headroom** is a low share of households already on satellite internet. **Competition** is a low number of cable, fiber and fixed wireless 100/20 options per home, with fixed wireless counted extra. Fit is their weighted geometric mean (relative weights <Value data={info} column=w_need />, <Value data={info} column=w_ability />, <Value data={info} column=w_headroom /> and <Value data={info} column=w_competition />), so a county can't hide a weak input behind a strong one. Score is unserved households times fit. The [methodology](/methodology) has the tier rules and the data sources.

## What's uncertain

- **Provider filings.** FCC availability is self-reported. A few counties look wrong, and the model leaves them as filed rather than guessing.
- **Speed tests.** Ookla data covers all fixed internet, not Starlink, and tests cluster where people test, so it gets only 30% of the need input.
- **Capacity.** The biggest gap. Starlink has run waitlists and congestion charges in some regions, so a county with strong demand may be one to hold, not push. That needs a capacity model, which is the next big piece; until then nothing is in the Hold tier.
- **Competition.** Fixed wireless and cable and fiber now count in the score, but provider counts are at any speed, and new fiber funded by state broadband grants isn't in yet. Both need location-level data, which comes with the capacity model.

## What Starlink's own data would change

Orders and churn by county would replace the proxy for demand with the real thing. Cell-level capacity would turn the Hold tier from a scenario into a fact. Install lead times would show where demand is already outrunning supply. Public data gets to a sensible shortlist; internal data would decide it.

<small>Unofficial personal project, not affiliated with or endorsed by SpaceX or Starlink. Data as of <Value data={info} column=built_on />.</small>
