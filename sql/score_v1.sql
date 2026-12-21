-- v1 county score. The brace placeholders come from config/weights.yaml via smm.score_v1.
-- Needs views county_base (weekend 1), ookla_county (weekend 2) and county_competitors (weekend 5).
-- unserved_hh is the market size used in the score (urban weighted); unserved_hh_all is the plain count.
WITH base AS (
    SELECT
        b.county_fips,
        b.county_name,
        b.households,
        b.median_hh_income,
        b.satellite_share,
        b.share_terrestrial_100_20,
        1 - b.share_terrestrial_100_20                           AS fcc_gap,
        b.households * (1 - b.share_terrestrial_100_20)          AS unserved_hh_all,
        -- market size: rural unserved households count fully, urban ones at urban_weight.
        -- The urban/rural split comes from FCC unit counts and is applied to the ACS household count.
        -- A county with no split (no Urban or Rural rows) keeps its full count.
        b.households * (1 - b.share_terrestrial_100_20) * CASE
            WHEN coalesce(b.fcc_unserved_urban, 0) + coalesce(b.fcc_unserved_rural, 0) > 0
            THEN (coalesce(b.fcc_unserved_rural, 0) + {urban_weight} * coalesce(b.fcc_unserved_urban, 0))
                 / (coalesce(b.fcc_unserved_urban, 0) + coalesce(b.fcc_unserved_rural, 0))
            ELSE 1 END                                           AS unserved_hh,
        coalesce(b.fcc_unserved_rural, 0)
          / nullif(coalesce(b.fcc_unserved_urban, 0) + coalesce(b.fcc_unserved_rural, 0), 0) AS rural_share_unserved,
        o.median_tile_down_mbps,
        o.share_tests_below_100_20,
        coalesce(o.ookla_tests, 0)                               AS ookla_tests,
        coalesce(o.ookla_tests, 0) >= {min_tests}                AS has_ookla,
        c.competitive_pressure,
        c.share_cable_100_20,
        c.share_fiber_100_20,
        c.share_fixed_wireless_100_20,
        c.share_cable_or_fiber_100_20,
        c.terrestrial_providers,
        c.wireless_carrier_providers,
        c.satellite_share_pre_starlink,
        c.satellite_hh_pre_starlink,
        c.satellite_pre_starlink_pct,
        c.conversion_target,
        b.households IS NOT NULL AND b.households > 0
          AND b.median_hh_income IS NOT NULL
          AND b.share_terrestrial_100_20 IS NOT NULL
          AND b.satellite_share IS NOT NULL
          AND c.competitive_pressure IS NOT NULL                 AS complete
    FROM county_base b
    LEFT JOIN ookla_county o USING (county_fips)
    LEFT JOIN county_competitors c USING (county_fips)
),
ranked AS (
    -- percent_rank: 0 for the lowest county, 1 for the highest; ties share a value
    SELECT *,
        percent_rank() OVER (ORDER BY fcc_gap)                   AS r_fcc_gap,
        percent_rank() OVER (PARTITION BY has_ookla ORDER BY median_tile_down_mbps DESC) AS r_slow_raw,
        percent_rank() OVER (ORDER BY median_hh_income)          AS r_income,
        percent_rank() OVER (ORDER BY satellite_share DESC)      AS r_headroom,
        percent_rank() OVER (ORDER BY unserved_hh)               AS r_market,
        -- less competition ranks higher: the most contested county gets 0
        percent_rank() OVER (ORDER BY competitive_pressure DESC) AS r_competition
    FROM base
    WHERE complete
),
inputs AS (
    SELECT *,
        greatest({floor},
            CASE WHEN has_ookla THEN {w_fcc} * r_fcc_gap + {w_ookla} * r_slow_raw
                 ELSE r_fcc_gap END)                             AS p_need,
        greatest({floor},
            r_income * CASE WHEN median_hh_income < {income_floor} THEN {income_factor} ELSE 1 END) AS p_ability,
        greatest({floor}, r_headroom)                            AS p_headroom,
        greatest({floor}, r_competition)                         AS p_competition
    FROM ranked
),
fit AS (
    SELECT *,
        exp(({w_need} * ln(p_need) + {w_ability} * ln(p_ability) + {w_headroom} * ln(p_headroom)
             + {w_competition} * ln(p_competition))
            / ({w_need} + {w_ability} + {w_headroom} + {w_competition})) AS fit
    FROM inputs
),
scored AS (
    SELECT *,
        unserved_hh * fit                                        AS score,
        percent_rank() OVER (ORDER BY fit)                       AS fit_pct,
        percent_rank() OVER (ORDER BY unserved_hh * fit)         AS score_pct
    FROM fit
)
SELECT
    b.county_fips,
    b.county_name,
    b.households,
    b.median_hh_income,
    b.satellite_share,
    b.share_terrestrial_100_20,
    b.unserved_hh,
    b.unserved_hh_all,
    b.rural_share_unserved,
    b.median_tile_down_mbps,
    b.share_tests_below_100_20,
    b.ookla_tests,
    b.has_ookla,
    b.competitive_pressure,
    b.share_cable_100_20,
    b.share_fiber_100_20,
    b.share_fixed_wireless_100_20,
    b.share_cable_or_fiber_100_20,
    b.terrestrial_providers,
    b.wireless_carrier_providers,
    b.satellite_share_pre_starlink,
    b.satellite_hh_pre_starlink,
    b.satellite_pre_starlink_pct,
    b.conversion_target,
    s.p_need,
    s.p_ability,
    s.p_headroom,
    s.p_competition,
    s.r_market                                                   AS p_market,
    s.fit,
    s.fit_pct,
    s.score_pct,
    s.score,
    rank() OVER (ORDER BY s.score DESC NULLS LAST)               AS score_rank,
    CASE
        WHEN NOT b.complete THEN 'Insufficient data'
        WHEN b.median_hh_income < {income_floor} THEN 'Low priority'
        WHEN s.score_pct >= {push_score} AND s.fit_pct >= {push_fit} THEN 'Push'
        WHEN s.score_pct >= {grow_score} AND s.fit_pct >= {grow_fit} THEN 'Grow'
        WHEN s.fit_pct >= {grow_any_fit} THEN 'Grow'
        ELSE 'Low priority'
    END                                                          AS tier
FROM base b
LEFT JOIN scored s USING (county_fips)
ORDER BY score_rank
