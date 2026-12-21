---
title: Methodology
---

```sql info
select * from meta.build_info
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
- **Hold:** strong demand in an area that is likely congested. This needs the capacity model, which comes later, so no county is Hold yet.

Score tracks market size closely. That is why a big metro with good service but many unserved households in total, such as Los Angeles, can still rank high, and why Grow also needs fit.

## Competitors and conversion targets

The competitor layer uses the same FCC files as the rest of the model. The share of homes offered 100/20 by each technology comes from the FCC's county summary, which has a row per technology. Providers by name come from the FCC provider summary, which gives each provider's share of a county's homes but has no speed or technology split, so provider counts are at any speed. Each county page lists them.

A **conversion target** is a county where many households were on satellite internet before Starlink sold to consumers and few homes can get cable or fiber at 100/20: a 2015-2019 satellite share in the top quarter of counties, and cable or fiber 100/20 for under half of homes. The 2015-2019 survey ends before Starlink's public beta in October 2020, so that satellite share is Viasat, HughesNet and similar, the customers most likely to switch. It is a flag, not part of the score. This build has <Value data={info} column=conversion_targets /> of them. Some of those households may have switched already: the satellite share in the newer survey also includes Starlink.

## Limits

- **Public data only.** The model can't see Starlink's orders, churn, cell capacity or install lead times. Those would change the answer more than any tweak to the weights.
- **Self-reported availability.** The FCC map is built from what providers file, and some filings look off. Three counties (Beaver and Westmoreland in Pennsylvania, Cecil in Maryland) show about 1% Starlink coverage while their neighbours show about 99.9%. They are left as reported.
- **Speed tests.** Ookla measures all fixed internet in a tile, not Starlink, and tests cluster where people test. That is why it is only 30% of need.
- **Connecticut.** The ACS now reports Connecticut as 9 planning regions while the FCC uses the 8 old counties. Towns are rolled up to the old counties, so median income there is a household-weighted average of town medians.
- **Providers at any speed.** The provider counts include providers that sell slower service. Which provider offers 100/20 with which technology needs the FCC's location-level files, which the capacity model brings in for a few states.
- **Counties that changed.** Chugach and Copper River in Alaska were split off in 2019, so the 2015-2019 survey has no row for them and their conversion flag is unknown.
- **Territories.** American Samoa, Guam, the Northern Mariana Islands and the US Virgin Islands have no ACS county data and are left out.

## Sources and licenses

| Source | Used for | As of | License |
| --- | --- | --- | --- |
| [FCC National Broadband Map](https://broadbandmap.fcc.gov/) | availability by technology and speed; providers by name | <Value data={info} column=fcc_as_of /> | US government, public |
| [Census ACS 5-year](https://www.census.gov/programs-surveys/acs) | households, income, internet subscriptions | <Value data={info} column=acs_vintage /> | public domain |
| [Census ACS 5-year](https://www.census.gov/programs-surveys/acs), before Starlink | satellite subscriptions for the conversion flag | <Value data={info} column=pre_starlink_acs /> | public domain |
| [Ookla open data](https://registry.opendata.aws/speedtest-global-performance/) | median fixed download per county | <Value data={info} column=ookla_quarter /> | CC BY-NC-SA 4.0 |
| [Census cartographic boundaries](https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html) | county outlines | 2021 | public domain |

This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.

Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps. Based on this project's analysis of Speedtest® by Ookla® Global Fixed and Mobile Network Performance Maps for <Value data={info} column=ookla_quarter />. Ookla trademarks used under license and reprinted with permission. The county scores on this site are derived from Ookla data, so they are shared under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) for noncommercial use.

Unofficial personal project. Not affiliated with or endorsed by SpaceX or Starlink. Site built <Value data={info} column=built_on />.
