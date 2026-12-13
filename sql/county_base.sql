-- One row per county: households and income from ACS, terrestrial 100/20 availability from FCC.
-- Placeholders {county}, {area}, {urban}, {rural}, {res} and {terrestrial} come from config/weights.yaml.
WITH fcc AS (
    SELECT
        geography_id                         AS county_fips,
        TRY_CAST(total_units AS DOUBLE)      AS fcc_units,
        TRY_CAST(speed_100_20 AS DOUBLE)     AS share_100_20_raw
    FROM fcc_geo_summary
    WHERE geography_type = '{county}'
      AND area_data_type = '{area}'
      AND biz_res = '{res}'
      AND technology = '{terrestrial}'
),
-- FCC locations without terrestrial 100/20, split by the Census urban/rural flag of the area
area AS (
    SELECT
        geography_id AS county_fips,
        sum(units * (1 - share)) FILTER (WHERE area_data_type = '{urban}') AS fcc_unserved_urban,
        sum(units * (1 - share)) FILTER (WHERE area_data_type = '{rural}') AS fcc_unserved_rural
    FROM (
        SELECT geography_id, area_data_type, TRY_CAST(total_units AS DOUBLE) AS units,
               TRY_CAST(speed_100_20 AS DOUBLE)
                 / CASE WHEN max(TRY_CAST(speed_100_20 AS DOUBLE)) OVER () > 1.5 THEN 100 ELSE 1 END AS share
        FROM fcc_geo_summary
        WHERE geography_type = '{county}'
          AND area_data_type IN ('{urban}', '{rural}')
          AND biz_res = '{res}'
          AND technology = '{terrestrial}'
    )
    GROUP BY 1
)
SELECT
    a.county_fips,
    a.county_name,
    a.households,
    a.median_hh_income,
    a.hh_satellite / NULLIF(a.households, 0)   AS satellite_share,
    a.hh_no_internet / NULLIF(a.households, 0) AS no_internet_share,
    f.fcc_units,
    -- the FCC files may give shares as 0-1 or 0-100; normalise to 0-1
    CASE WHEN max(f.share_100_20_raw) OVER () > 1.5 THEN f.share_100_20_raw / 100
         ELSE f.share_100_20_raw END           AS share_terrestrial_100_20,
    ar.fcc_unserved_urban,
    ar.fcc_unserved_rural
FROM acs a
LEFT JOIN fcc f USING (county_fips)
LEFT JOIN area ar USING (county_fips)
