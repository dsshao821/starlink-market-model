---
title: All counties
---

```sql all_counties
select
    score_rank,
    county_name,
    state,
    tier,
    market_hh,
    fit,
    median_hh_income,
    '/county/' || county_fips as link
from counties.county_score
order by score_rank nulls last, county_fips
```

```sql by_state
select state, county_fips, county_name, tier
from counties.county_score
order by state, county_name
```

```sql states
select distinct state from counties.county_score order by state
```

Every county in the model, ranked by score. Search by name or state, sort any column, and click a row for the county's page.

<DataTable data={all_counties} link=link search=true rows=50>
    <Column id=score_rank title="Rank" />
    <Column id=county_name title="County" />
    <Column id=state title="State" />
    <Column id=tier title="Tier" />
    <Column id=market_hh title="Unserved households (weighted)" fmt="#,##0" />
    <Column id=fit title="Fit (0 to 1)" fmt="0.00" />
    <Column id=median_hh_income title="Median income" fmt="usd0" />
</DataTable>

## By state

{#each states as s}
<details>
<summary>{s.state}</summary>

{#each by_state.filter((d) => d.state === s.state) as c}
<a href="/county/{c.county_fips}">{c.county_name}</a> ({c.tier})<br/>
{/each}

</details>
{/each}
