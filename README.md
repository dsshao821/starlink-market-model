# CelesTrak Starlink snapshots

Written once a day by the celestrak workflow on main (`python -m smm.celestrak`).

- `starlink_daily.csv`: satellites listed, how many are at operating altitude, and how many of those are in each inclination band.
- `starlink_shells_latest.csv`: the latest day's satellites by inclination band and 50 km altitude band.

Counts derived from CelesTrak GP data (https://celestrak.org), downloaded once a day under its usage policy.
