---
title: Where should Starlink sell next?
description: An unofficial county-level model of where Starlink has the best sales opportunity, built on public data.
# no table of contents here, so the Top 25 table has room for all its columns
hide_toc: true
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

```sql map_counties
select
    county_fips,
    county_name,
    tier,
    score_rank,
    market_hh,
    reason,
    '/county/' || county_fips as link,
    case tier when 'Push' then 1 when 'Grow' then 2 when 'Hold' then 3 when 'Low priority' then 4 else 5 end as tier_order
from counties.county_score
order by tier_order, score_rank
```

```sql top25
select
    score_rank,
    -- county_name ends in the full state name; the State column already says it
    regexp_replace(county_name, ', [^,]+$', '') as county,
    state,
    tier,
    market_hh,
    fit,
    median_hh_income,
    share_terrestrial_100_20,
    satellite_share,
    '/county/' || county_fips as link
from counties.county_score
where score_rank <= 25
order by score_rank
```

An unofficial model that ranks <Value data={info} column=scored fmt="#,##0" /> of the <Value data={info} column=counties fmt="#,##0" /> counties and county equivalents in the US and Puerto Rico by how good a sales opportunity they are for Starlink: unmet demand for fast internet, ability to pay, and how little satellite service is already in use. Built on public FCC, Census and Ookla data. Not affiliated with or endorsed by SpaceX or Starlink.

You can also ask it questions in plain English through its MCP server. [See four example answers](#mcp-examples).

<HowItsBuilt />

<Grid cols=4>
  <BigValue data={info} value=push title="Push counties" fmt="#,##0" />
  <BigValue data={info} value=grow title="Grow counties" fmt="#,##0" />
  <BigValue data={info} value=hold title="Hold (capacity-checked states)" fmt="#,##0" />
  <BigValue data={info} value=low_priority title="Low priority" fmt="#,##0" />
  <BigValue data={info} value=insufficient title="Not scored" fmt="#,##0" />
</Grid>

**Push** means strong fit and a large market. **Grow** means a good fit but a smaller or weaker market. **Low priority** means good existing internet, weak fit, or a median income below <Value data={info} column=income_floor fmt=usd0 /> a year. **Hold** means strong demand in an area where Starlink's network is likely full. Hold covers only <Value data={info} column=capacity_states_text /> for now and rests on an assumed cell capacity, not on Starlink data. [How the score works](/methodology).

## The map

Click a county to see why it scored the way it did.

<CountyMap data={map_counties} height=520 />

<div id="mcp-examples"></div>

## Ask it in plain English

The model also comes as an MCP server, so Claude can answer questions about any county with the model's own numbers: why it got its tier, who competes there, how counties compare, and what changes under other assumptions.

<McpExamples />

## Top 25 counties

Ranked by score, which is the number of households without terrestrial 100/20 Mbps service (each urban one counts as <Value data={info} column=urban_weight fmt="0.00" /> of a household) times fit. Big markets rank high, so a well-served metro can still make the list on the size of its gap.

<DataTable data={top25} link=link rows=25 wrapTitles=true>
    <Column id=score_rank title="Rank" />
    <Column id=county title="County" />
    <Column id=state title="State" />
    <Column id=tier title="Tier" />
    <Column id=market_hh title="Unserved homes (weighted)" fmt="#,##0" />
    <Column id=fit title="Fit (0 to 1)" fmt="0.00" />
    <Column id=median_hh_income title="Median income" fmt="usd0" />
    <Column id=share_terrestrial_100_20 title="Served at 100/20" fmt="pct0" />
    <Column id=satellite_share title="Satellite share" fmt="pct1" />
</DataTable>

[All counties](/counties) · [Methodology](/methodology) · [Write-up](/write-up)

<small>Built on <Value data={info} column=built_on /> from Census ACS <Value data={info} column=acs_vintage /> estimates, Ookla fixed tiles for <Value data={info} column=ookla_quarter /> and the FCC National Broadband Map. Speedtest® by Ookla® data is used under CC BY-NC-SA 4.0; see <a href="/methodology#sources-and-licenses">Methodology</a>.</small>
