---
title: County
hide_title: true
---

```sql county
select
    c.*,
    rank() over (partition by state order by score desc nulls last) as state_rank,
    count(*) over (partition by state) as state_counties,
    count(score) over () as scored_counties
from counties.county_score c
qualify county_fips = '${params.county_fips}'
```

```sql county_inputs
select 1 as sort, 'Need' as input, p_need as percentile,
       'Share of locations without terrestrial 100/20 Mbps, blended with slow Ookla speeds' as what
from counties.county_score where county_fips = '${params.county_fips}'
union all
select 2, 'Ability to pay', p_ability, 'Median household income, halved below the income floor'
from counties.county_score where county_fips = '${params.county_fips}'
union all
select 3, 'Headroom', p_headroom, 'Low existing satellite subscription share'
from counties.county_score where county_fips = '${params.county_fips}'
union all
select 4, 'Competition', p_competition, 'Few cable, fiber or fixed wireless 100/20 options per home'
from counties.county_score where county_fips = '${params.county_fips}'
union all
select 5, 'Market size', p_market, 'Unserved households, urban ones weighted down (not part of fit)'
from counties.county_score where county_fips = '${params.county_fips}'
order by sort
```

```sql county_competition
select 1 as sort, 'Homes offered cable at 100/20 Mbps' as measure, share_cable_100_20::double as value, 'pct0' as fmt_name
from counties.county_score where county_fips = '${params.county_fips}'
union all select 2, 'Homes offered fiber at 100/20 Mbps', share_fiber_100_20, 'pct0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 3, 'Homes offered fixed wireless at 100/20 Mbps', share_fixed_wireless_100_20, 'pct0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 4, 'Competitive pressure (100/20 options per home, fixed wireless x1.5)', competitive_pressure, 'num2'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 5, 'Terrestrial providers covering 10%+ of homes (any speed)', terrestrial_providers, 'num0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 6, 'Households on satellite internet in 2015-2019, before Starlink', satellite_share_pre_starlink, 'pct1'
from counties.county_score where county_fips = '${params.county_fips}'
order by sort
```

```sql county_providers
select provider,
       case kind when 'terrestrial' then case when wireless_carrier then 'Terrestrial (national wireless carrier)'
                                               else 'Terrestrial' end
                 when 'starlink' then 'Starlink'
                 when 'gso_satellite' then 'High-orbit satellite'
                 else 'Other low-orbit satellite' end as kind,
       coverage
from counties.county_providers
where county_fips = '${params.county_fips}'
order by kind = 'Starlink', coverage desc, provider
```

```sql conversion
select lower(cast(conversion_target as varchar)) as flag
from counties.county_score where county_fips = '${params.county_fips}'
```

```sql county_facts
select 'Households' as measure, households::double as value, 'num0' as fmt_name
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Median household income', median_hh_income, 'usd0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Locations served at 100/20 Mbps by wired or fixed wireless', share_terrestrial_100_20, 'pct1'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Households without that service', unserved_hh, 'num0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Of those, share in rural areas', rural_share_unserved, 'pct0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Households on satellite internet', satellite_share, 'pct1'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Median Ookla fixed download (Mbps)', median_down_mbps, 'num0'
from counties.county_score where county_fips = '${params.county_fips}'
union all select 'Ookla speed tests', ookla_tests, 'num0'
from counties.county_score where county_fips = '${params.county_fips}'
```

{#if county.length}

# {county[0].county_name}

<Grid cols=4>
  <BigValue data={county} value=tier title="Tier" />
  <BigValue data={county} value=score_rank title="National rank" fmt="#,##0" />
  <BigValue data={county} value=state_rank title="Rank in state" fmt="#,##0" />
  <BigValue data={county} value=fit title="Fit (0 to 1)" fmt="0.00" />
</Grid>

{county[0].reason}

## How it compares with other counties

Each input is a percentile across all scored counties: 1.0 is the highest in the country. Fit combines need, ability to pay, headroom and competition; score is market size times fit.

<BarChart
    data={county_inputs}
    x=input
    y=percentile
    swapXY=true
    yMax=1
    yFmt="0.00"
    sort=false
    labels=true
    title="Percentile among scored counties"
/>

## The numbers behind it

<DataTable data={county_facts} rows=all>
    <Column id=measure title="Measure" />
    <Column id=value title="Value" fmtColumn=fmt_name />
</DataTable>

{#if county[0].has_ookla === false || county[0].has_ookla === 'False'}

This county has too few Ookla speed tests, so need comes from the FCC data alone.

{/if}

## Competition

{#if conversion[0].flag === 'true'}

**Conversion target.** Many households here were on satellite internet before Starlink sold to consumers (Viasat, HughesNet and similar), and few homes can get cable or fiber at 100/20. This is a flag, not part of the score.

{/if}

<DataTable data={county_competition} rows=all>
    <Column id=measure title="Measure" />
    <Column id=value title="Value" fmtColumn=fmt_name />
</DataTable>

Providers below cover the share of homes shown at any speed, from the FCC provider summary. The largest terrestrial providers are listed, up to 10, with every satellite one.

<DataTable data={county_providers} rows=all>
    <Column id=provider title="Provider" />
    <Column id=kind title="Kind" />
    <Column id=coverage title="Share of homes" fmt=pct0 />
</DataTable>

{:else}

# County not found

There is no county with code {params.county_fips}. [Back to the map](/).

{/if}

[Back to the map](/) · [All counties](/counties) · [Methodology](/methodology)
