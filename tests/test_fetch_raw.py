"""Weekend 7: the downloader, against a fake FCC API and a fake BEAD site (no network)."""
import copy
import io
import json
import zipfile

import httpx
import pytest

from smm import fetch_raw
from smm.fetch_raw import FetchError, fetch_bead, fetch_fcc, pick_location_files
from smm.paths import config

ENV = {"FCC_USERNAME": "me@example.com", "FCC_API_TOKEN": "secret-token"}


def listing():
    rows = []
    for fips in ("53", "13", "06"):
        for code, name in (("61", "NGSO_Satellite"), ("40", "Cable"), ("70", "Unlicensed_Fixed_Wireless")):
            rows.append({"file_id": f"{fips}{code}", "category": "State", "subcategory": "Location Coverage",
                         "technology_type": "Fixed Broadband", "technology_code": code, "state_fips": fips,
                         "file_type": "csv", "record_count": "1000",
                         "file_name": f"bdc_{fips}_{name}_fixed_broadband_J26_10dec2026"})
    # things that must not be picked
    rows += [
        {"file_id": "x1", "category": "State", "technology_type": "Mobile Broadband", "state_fips": "53", "file_type": "csv",
         "file_name": "bdc_53_4G_mobile"},
        {"file_id": "x2", "category": "State", "technology_type": "Fixed Broadband", "state_fips": "53", "file_type": "gis",
         "file_name": "bdc_53_Cable_fixed_broadband_J26_shp"},
        {"file_id": "x3", "category": "Provider", "technology_type": "Fixed Broadband", "state_fips": "53",
         "file_type": "csv", "file_name": "bdc_53_provider_130000"},
        {"file_id": "x4", "category": "Summary", "subcategory": "Summary by Geography Type", "technology_type": "Fixed Broadband",
         "file_type": "csv", "file_name": "bdc_us_fixed_broadband_summary_by_geography"},
    ]
    return rows


def zip_bytes(name):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name + ".csv", "frn,provider_id\n")
    return buf.getvalue()


def fake_fcc(calls, token="secret-token", throttle_once=False, as_of=str(config()["fcc"]["as_of"]), list_rows=None):
    state = {"throttled": False}

    def handler(request: httpx.Request):
        calls.append(request)
        if request.headers.get("hash_value") != token:
            return httpx.Response(401, json={"status": "error", "message": "bad token"})
        path = request.url.path
        if path.endswith("/listAsOfDates"):
            return httpx.Response(200, json={"data": [{"data_type": "availability", "as_of_date": as_of},
                                                      {"data_type": "challenge", "as_of_date": "2026-07-01"}]})
        if "/listAvailabilityData/" in path:
            return httpx.Response(200, json={"data": listing() if list_rows is None else list_rows})
        if "/downloadFile/availability/" in path:
            if throttle_once and not state["throttled"]:
                state["throttled"] = True
                return httpx.Response(429)
            fid = path.rsplit("/", 1)[-1]
            name = next(r["file_name"] for r in listing() if r["file_id"] == fid)
            return httpx.Response(200, content=zip_bytes(name))
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_pick_keeps_state_fixed_csvs_only():
    picked = pick_location_files(listing(), {"WA": "53", "GA": "13"})
    assert sorted(r["file_id"] for r in picked["WA"]) == ["5340", "5361", "5370"]
    assert len(picked["GA"]) == 3


def test_fetch_fcc_downloads_each_states_zips(tmp_path, capsys):
    calls = []
    out = fetch_fcc(config(), ENV, fake_fcc(calls), root=tmp_path, pause=0)
    assert sorted(p.name for p in out["WA"]) == [
        "bdc_53_Cable_fixed_broadband_J26_10dec2026.zip", "bdc_53_NGSO_Satellite_fixed_broadband_J26_10dec2026.zip",
        "bdc_53_Unlicensed_Fixed_Wireless_fixed_broadband_J26_10dec2026.zip"]
    assert all(zipfile.is_zipfile(p) for p in out["GA"])
    assert sorted(out) == sorted(s.upper() for s in config()["capacity"]["states"])   # CA comes from config alone
    assert all(p.parent.name == "CA" and p.name.startswith("bdc_06_") for p in out.get("CA", []))
    assert all(c.headers["username"] == "me@example.com" and "User-Agent" in c.headers for c in calls)
    assert "secret-token" not in capsys.readouterr().out
    # a second run downloads nothing
    calls2 = []
    fetch_fcc(config(), ENV, fake_fcc(calls2), root=tmp_path, pause=0)
    assert not [c for c in calls2 if "downloadFile" in c.url.path]


def test_fetched_zips_feed_the_location_loader(tmp_path):
    from smm.locations import state_files
    fetch_fcc(config(), ENV, fake_fcc([]), root=tmp_path, pause=0)
    files = state_files("WA", tmp_path)
    assert len(files) == 3 and all(f.suffix == ".csv" for f in files)


def test_list_only_downloads_nothing(tmp_path):
    calls = []
    fetch_fcc(config(), ENV, fake_fcc(calls), root=tmp_path, list_only=True, pause=0)
    assert not [c for c in calls if "downloadFile" in c.url.path]
    assert not list((tmp_path / "WA").glob("*.zip"))


def test_a_429_is_waited_out(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_raw, "RETRY_429_SECONDS", 0)
    out = fetch_fcc(config(), ENV, fake_fcc([], throttle_once=True), root=tmp_path, pause=0)
    assert len(out["WA"]) == 3


@pytest.mark.parametrize("env, client_kw, msg", [
    ({}, {}, "Set FCC_USERNAME and FCC_API_TOKEN"),
    (ENV | {"FCC_API_TOKEN": "wrong"}, {}, "refused .*HTTP 401"),
    (ENV, {"as_of": "2020-12-31"}, f"fcc.as_of is {config()['fcc']['as_of']}"),
    (ENV, {"list_rows": [{"file_id": "1", "category": "Provider", "technology_type": "Fixed Broadband"}]},
     "No state-level fixed broadband files for WA"),
])
def test_fetch_fcc_errors_are_plain(tmp_path, env, client_kw, msg):
    with pytest.raises(FetchError, match=msg):
        fetch_fcc(config(), env, fake_fcc([], **client_kw), root=tmp_path, pause=0)


def test_an_error_page_is_not_saved_as_a_zip(tmp_path):
    def handler(request):
        if "listAsOfDates" in request.url.path:
            return httpx.Response(200, json={"data": [{"data_type": "availability", "as_of_date": str(config()["fcc"]["as_of"])}]})
        if "listAvailabilityData" in request.url.path:
            return httpx.Response(200, json={"data": listing()})
        return httpx.Response(200, content=b"<html>maintenance</html>")
    with pytest.raises(FetchError, match="isn't a ZIP"):
        fetch_fcc(config(), ENV, httpx.Client(transport=httpx.MockTransport(handler)), root=tmp_path, pause=0)
    assert not list(tmp_path.rglob("*.zip")) and not list(tmp_path.rglob("*.part"))


def test_fetch_bead_saves_the_names_the_loader_reads(tmp_path):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"PAR1" + b"\0" * 20 + b"PAR1")
    out = fetch_bead(config(), httpx.Client(transport=httpx.MockTransport(handler)), raw=tmp_path, pause=0)
    assert sorted(p.name for p in out.values()) == ["LOCATION.parquet", "PROJECT.parquet", "SUBGRANTEE.parquet"]
    assert all(u.startswith("https://broadbandexpanded.com/files/data/bead/") for u in seen)


def test_fetch_bead_refuses_a_web_page(tmp_path):
    cfg = copy.deepcopy(config())
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"<!doctype html>")))
    with pytest.raises(FetchError, match="isn't a parquet file"):
        fetch_bead(cfg, client, raw=tmp_path, pause=0)
