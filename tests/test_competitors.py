"""Weekend 5: the competitor layer, on the made-up FCC fixtures."""
import copy
from pathlib import Path

import duckdb
import pytest

from smm.competitors import build
from smm.ingest_acs import to_parquet
from smm.load_fcc import register
from smm.paths import config

FIX = Path(__file__).parent / "fixtures"
ACS_2019 = [
    ["NAME", "B19013_001E", "B28002_001E", "B28002_002E", "B28002_009E", "B28002_010E", "B28002_013E", "state", "county"],
    ["Los Angeles County, California", "60000", "3400000", "2900000", "60000", "20000", "400000", "06", "037"],
    ["Yukon-Koyukuk Census Area, Alaska", "30000", "2000", "1100", "400", "350", "800", "02", "290"],
]


def cfg_for_fixtures():
    cfg = copy.deepcopy(config())
    cfg["fcc"]["starlink_provider_id"] = None
    return cfg


def run(tmp_path, acs=True, cfg=None):
    con = duckdb.connect()
    register(con, FIX)
    acs_path = tmp_path / "acs_2019.parquet"
    if acs:
        to_parquet(ACS_2019, acs_path)
    rel = build(con, cfg or cfg_for_fixtures(), acs_path)
    rows = {r[0]: dict(zip(rel.columns, r)) for r in rel.fetchall()}
    return con, rows


def test_technology_shares_and_pressure(tmp_path):
    _, rows = run(tmp_path)
    assert set(rows) == {"06037", "02290", "15005"}          # every county with an Any Terrestrial row
    la, yk, kal = rows["06037"], rows["02290"], rows["15005"]
    # Total rows only: LA's Urban cable row (0.91) is not used
    assert (la["share_cable_100_20"], la["share_fiber_100_20"]) == (0.90, 0.40)
    assert (la["share_fixed_wireless_100_20"], la["share_cable_or_fiber_100_20"]) == (0.60, 0.95)
    # pressure = cable + fiber + 1.5 x fixed wireless
    assert la["competitive_pressure"] == pytest.approx(0.90 + 0.40 + 1.5 * 0.60)
    # Yukon has no cable row at all, so cable counts as 0, not missing
    assert yk["share_cable_100_20"] == 0 and yk["competitive_pressure"] == pytest.approx(0.05 + 1.5 * 0.08)
    # Kalawao has only the Any Terrestrial row: no options, no providers
    assert kal["competitive_pressure"] == 0 and kal["terrestrial_providers"] == 0


def test_provider_counts_and_kinds(tmp_path):
    con, rows = run(tmp_path)
    la, yk = rows["06037"], rows["02290"]
    # LA: ExampleNet (two provider_ids, one name) and T-Mobile; Starlink, Viasat and HughesNet are satellite
    assert la["terrestrial_providers"] == 2 and la["wireless_carrier_providers"] == 1
    assert la["gso_satellite_providers"] == 2
    # Yukon: the WISP covers 5% of homes, under the 10% bar, and T-Mobile's 0% row is dropped. Hughes Computer
    # Services is a local ISP, not HughesNet, so it is terrestrial (the real FCC list has one)
    assert yk["terrestrial_providers"] == 1 and yk["gso_satellite_providers"] == 1
    prov = {(r[0], r[1]): r for r in con.execute(
        "SELECT county_fips, provider, kind, wireless_carrier, coverage, provider_ids FROM comp_providers").fetchall()}
    assert prov[("06037", "Starlink")][2] == "starlink"
    assert prov[("06037", "HughesNet")][2] == "gso_satellite" and prov[("06037", "Viasat")][2] == "gso_satellite"
    assert prov[("06037", "ExampleNet")][4:] == (0.80, 2)              # largest coverage of the two ids
    assert prov[("06037", "T-Mobile Home Internet")][3] is True
    assert prov[("02290", "Tiny Rural WISP LLC")][2] == "terrestrial"   # no brand name: holding company
    assert prov[("02290", "Hughes Computer Services Inc.")][2] == "terrestrial"
    assert ("02290", "T-Mobile Home Internet") not in prov
    assert not any(k[1] == "ExampleNet" and k[0] == "06037" and v[2] != "terrestrial" for k, v in prov.items())


def test_conversion_target(tmp_path):
    _, rows = run(tmp_path)
    la, yk, kal = rows["06037"], rows["02290"], rows["15005"]
    assert yk["satellite_share_pre_starlink"] == pytest.approx(0.2) and yk["satellite_hh_pre_starlink"] == 400
    # Yukon: the higher pre-Starlink satellite share and almost no cable or fiber -> conversion target
    assert yk["satellite_pre_starlink_pct"] == 1.0 and yk["conversion_target"] is True
    # LA: low satellite share and 95% cable or fiber
    assert la["conversion_target"] is False
    # Kalawao has no ACS 2015-2019 row: unknown, not False
    assert kal["conversion_target"] is None and kal["satellite_pre_starlink_pct"] is None


def test_without_the_pre_starlink_pull(tmp_path):
    _, rows = run(tmp_path, acs=False)
    assert all(r["conversion_target"] is None for r in rows.values())
    assert rows["06037"]["competitive_pressure"] > 0


def test_wrong_technology_label_lists_the_real_ones(tmp_path):
    cfg = cfg_for_fixtures()
    cfg["competition"]["technology_labels"]["fixed_wireless"] = "Any Fixed Wireless"   # not an FCC row name
    with pytest.raises(SystemExit) as e:
        run(tmp_path, cfg=cfg)
    assert "Any Fixed Wireless" in str(e.value) and "All Fixed Wireless" in str(e.value)
