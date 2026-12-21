"""Weekend 6: the release check and the CelesTrak snapshot, with every HTTP answer faked."""
import csv
import datetime as dt
import json

import httpx
import pytest

from smm import celestrak, freshness
from smm.paths import config

TODAY = dt.date(2026, 12, 21)
INFO = {"built_on": "2026-12-20", "acs_vintage": "2020-2024 5-year", "ookla_quarter": "2026 Q3",
        "fcc_as_of": "2026-06-30"}


def s3_listing(*quarters) -> str:
    keys = "".join(
        f"<Contents><Key>parquet/performance/type=fixed/year={y}/quarter={q}/"
        f"{y}-{3 * (q - 1) + 1:02d}-01_performance_fixed_tiles.parquet</Key></Contents>"
        for y, q in quarters)
    return f'<?xml version="1.0"?><ListBucketResult>{keys}<IsTruncated>false</IsTruncated></ListBucketResult>'


def fake_sources(ookla=((2026, 2), (2026, 3)), acs_released=(2024,), fcc_dates=("2026-06-30",), seen=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        host, path = req.url.host, req.url.path
        if host.startswith("ookla-open-data"):
            return httpx.Response(200, text=s3_listing(*ookla))
        if host == "api.census.gov":
            year = int(path.split("/")[2])
            if year in acs_released:
                return httpx.Response(200, json={"name": "B19013_001E", "label": "Estimate!!Median"})
            return httpx.Response(404, text="error: unknown dataset")
        if host == "broadbandmap.fcc.gov":
            if req.headers.get("hash_value") != "tok":
                return httpx.Response(401, text="bad token tok-echo")
            return httpx.Response(200, json={"data": [
                *({"as_of_date": f"{d}T00:00:00", "data_type": "availability"} for d in fcc_dates),
                {"as_of_date": "2027-12-31T00:00:00", "data_type": "challenge"}]})
        return httpx.Response(500)
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------- freshness ----------

def test_parsers():
    assert freshness.parse_acs_vintage("2020-2024 5-year") == 2024
    assert freshness.parse_quarter("2026 Q3") == (2026, 3)
    assert freshness.next_fcc_as_of(dt.date(2026, 6, 30)) == dt.date(2026, 12, 31)
    assert freshness.next_fcc_as_of(dt.date(2026, 12, 31)) == dt.date(2027, 6, 30)
    with pytest.raises(ValueError):
        freshness.parse_quarter("Q3 2026")


def test_all_current_without_fcc_token():
    seen = []
    r = freshness.run_checks(INFO, TODAY, fake_sources(seen=seen), env={})
    states = {s["source"]: s["state"] for s in r["sources"]}
    assert states == {"fcc": "not_checked", "acs": "current", "ookla": "current"}
    assert r["status"] == "current"
    assert "2026-12-31" in r["sources"][0]["note"]
    assert not any(q.url.host == "broadbandmap.fcc.gov" for q in seen)  # no call without a token
    assert freshness.badge_text(r) == ("current, FCC unchecked (Dec 2026)", "#97ca00")


def test_new_releases_are_found_with_config_changes():
    client = fake_sources(ookla=((2026, 3), (2026, 4)), acs_released=(2024, 2025),
                          fcc_dates=("2026-06-30", "2026-12-31"))
    r = freshness.run_checks(INFO, TODAY, client, env={"FCC_USERNAME": "me", "FCC_API_TOKEN": "tok"})
    by = {s["source"]: s for s in r["sources"]}
    assert r["status"] == "update_available"
    assert by["ookla"]["latest"] == "2026 Q4" and by["ookla"]["config_change"] == "ookla.year: 2026 and ookla.quarter: 4"
    assert by["acs"]["latest"] == "2021-2025 5-year" and by["acs"]["config_change"] == "acs.vintage: 2025"
    assert by["fcc"]["latest"] == "2026-12-31"  # the challenge row is ignored
    body = freshness.issue_body(r)
    assert "`acs.vintage: 2025`" in body and "make rebuild" in body
    msg, colour = freshness.badge_text(r)
    assert msg == "new FCC, ACS, Ookla data (Dec 2026)" and colour == "#dfb317"


def test_fcc_failure_never_echoes_the_response():
    r = freshness.run_checks(INFO, TODAY, fake_sources(), env={"FCC_USERNAME": "me", "FCC_API_TOKEN": "nope"})
    fcc = r["sources"][0]
    assert fcc["state"] == "error" and "tok-echo" not in json.dumps(r)
    assert r["status"] == "error"
    assert freshness.badge_text(r)[0] == "check failed (Dec 2026)"


def test_census_outage_is_an_error_not_a_release():
    def handler(req):
        if req.url.host == "api.census.gov":
            return httpx.Response(503)
        return httpx.Response(200, text=s3_listing((2026, 3)))
    r = freshness.run_checks(INFO, TODAY, httpx.Client(transport=httpx.MockTransport(handler)), env={})
    assert {s["source"]: s["state"] for s in r["sources"]}["acs"] == "error"


def test_committed_build_info_is_readable():
    info = freshness.read_build_info()
    freshness.parse_acs_vintage(info["acs_vintage"])
    freshness.parse_quarter(info["ookla_quarter"])
    dt.date.fromisoformat(info["fcc_as_of"])


def test_cli_writes_report_and_badge(tmp_path, monkeypatch):
    monkeypatch.setattr(freshness, "REPORT_JSON", tmp_path / "freshness.json")
    monkeypatch.setattr(freshness, "BADGE_SVG", tmp_path / "freshness.svg")
    real = freshness.run_checks
    monkeypatch.setattr(freshness, "run_checks", lambda info, today: real(
        info, today, fake_sources(ookla=((2026, 4),)), env={}))
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert freshness.main(["--write", "--today", "2026-12-21", "--issue-body", str(tmp_path / "issue.md")]) == 0
    report = json.loads((tmp_path / "freshness.json").read_text())
    assert report["status"] == "update_available" and report["checked_on"] == "2026-12-21"
    svg = (tmp_path / "freshness.svg").read_text()
    assert svg.startswith("<svg") and "new Ookla data (Dec 2026)" in svg
    assert "status=update_available" in out.read_text()
    assert "ookla.quarter: 4" in (tmp_path / "issue.md").read_text()


# ---------- CelesTrak ----------

GP_HEADER = ("OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
             "ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,"
             "REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT")


def gp_row(name, norad, inc, mean_motion, epoch="2026-12-21T10:00:00.000000"):
    return f"{name},2026-001A,{epoch},{mean_motion},0.0001,{inc},10,20,30,0,U,{norad},999,100,0.0001,0.00001,0"


GP_CSV = "\n".join([
    GP_HEADER,
    gp_row("STARLINK-1", 1, 53.05, 15.06),    # ~550 km
    gp_row("STARLINK-2", 2, 53.22, 15.10),    # ~540 km
    gp_row("STARLINK-3", 3, 43.0, 15.40),     # ~480 km
    gp_row("STARLINK-4", 4, 97.66, 15.02),    # ~560 km, polar
    gp_row("STARLINK-5", 5, 70.0, 14.98),     # ~570 km
    gp_row("STARLINK-6", 6, 43.0, 16.10),     # ~300 km, still raising
    gp_row("STARLINK-7", 7, 33.0, 15.20, epoch="2026-12-01T00:00:00.000000"),  # stale element set
]) + "\n"

NOW = dt.datetime(2026, 12, 21, 13, 17, tzinfo=dt.timezone.utc)


def celestrak_client(status=200, text=GP_CSV, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, text=text)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_altitude_from_mean_motion():
    assert celestrak.mean_altitude_km(15.06) == pytest.approx(550, abs=10)
    assert celestrak.mean_altitude_km(16.10) < 400


def test_snapshot_counts_shells(tmp_path):
    cfg = config()["celestrak"]
    seen = []
    msg = celestrak.snapshot(tmp_path, cfg, NOW, celestrak_client(seen=seen))
    assert len(seen) == 1 and seen[0].headers["accept-encoding"]  # one compressed request
    assert "7 Starlink satellites listed, 6 at operating altitude" in msg
    with open(tmp_path / celestrak.DAILY_CSV, newline="") as fh:
        (row,) = list(csv.DictReader(fh))
    assert row["date"] == "2026-12-21" and row["fetched_at"] == "2026-12-21T13:17:00Z"
    assert (row["inc_53"], row["inc_43"], row["inc_33"], row["inc_70"], row["inc_97"], row["inc_other"]) == \
        ("2", "1", "1", "1", "1", "0")
    assert row["below_operating"] == "1" and row["stale_epochs"] == "1"
    with open(tmp_path / celestrak.SHELLS_CSV, newline="") as fh:
        shells = list(csv.DictReader(fh))
    assert sum(int(s["satellites"]) for s in shells) == 7
    assert {s["inclination_band"] for s in shells} == {"33", "43", "53", "70", "97"}


def test_snapshot_downloads_at_most_once_per_update(tmp_path):
    cfg = config()["celestrak"]
    celestrak.snapshot(tmp_path, cfg, NOW, celestrak_client())
    seen = []
    msg = celestrak.snapshot(tmp_path, cfg, NOW + dt.timedelta(minutes=90), celestrak_client(seen=seen))
    assert msg.startswith("Skipped") and seen == []
    # the next day adds a row, and a rerun on the same day after 2 hours replaces it
    celestrak.snapshot(tmp_path, cfg, NOW + dt.timedelta(days=1), celestrak_client())
    celestrak.snapshot(tmp_path, cfg, NOW + dt.timedelta(days=1, hours=3), celestrak_client())
    with open(tmp_path / celestrak.DAILY_CSV, newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["date"] for r in rows] == ["2026-12-21", "2026-12-22"]
    assert rows[1]["fetched_at"] == "2026-12-22T16:17:00Z"


@pytest.mark.parametrize("status", [301, 403, 404, 500, 503])
def test_snapshot_stops_on_any_non_200(tmp_path, status):
    seen = []
    with pytest.raises(celestrak.PolicyStop, match=f"HTTP {status}"):
        celestrak.snapshot(tmp_path, config()["celestrak"], NOW, celestrak_client(status, "blocked", seen))
    assert len(seen) == 1  # no retry
    assert not (tmp_path / celestrak.DAILY_CSV).exists()


def test_snapshot_rejects_a_page_that_isnt_gp_csv(tmp_path):
    with pytest.raises(celestrak.PolicyStop, match="isn't the GP CSV"):
        celestrak.snapshot(tmp_path, config()["celestrak"], NOW, celestrak_client(text="No GP data found"))


def test_issue_title_and_pending_badge():
    r = freshness.run_checks(INFO, TODAY, fake_sources(ookla=((2026, 4),), acs_released=(2024, 2025)), env={})
    assert freshness.issue_title(r) == "New source data: ACS 2021-2025 5-year; Ookla 2026 Q4"
    pending = {"checked_on": "2026-12-21", "build_date": "2026-12-20", "status": "pending", "sources": []}
    assert freshness.badge_text(pending) == ("not checked yet", "#9f9f9f")


def test_mcp_data_freshness_reports_the_release_check(tmp_path):
    from smm import mcp_data
    assert mcp_data.release_check(tmp_path / "missing.json") is None
    p = tmp_path / "freshness.json"
    p.write_text('{"status": "pending", "sources": []}')
    assert mcp_data.release_check(p) == {"checked_on": None, "status": "not run yet"}
    report = freshness.run_checks(INFO, TODAY, fake_sources(ookla=((2026, 4),)), env={})
    p.write_text(json.dumps(report))
    check = mcp_data.release_check(p)
    assert check["status"] == "a newer release is out"
    assert {"source": "Ookla open data, fixed tiles", "in_build": "2026 Q3", "newest": "2026 Q4",
            "state": "a newer release is out"} in check["sources"]
    # the committed file is read by the real tool
    assert "release_check" in mcp_data.Model.load().data_freshness()
