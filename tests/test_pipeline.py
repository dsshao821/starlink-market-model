"""The automated rebuild: FCC summary downloads, data contracts, schema drift, partitions, idempotency,
publishing, staleness and the workflow. Every network call and every pipeline step is faked."""
import copy
import csv
import datetime as dt
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import duckdb
import httpx
import pytest
import yaml

from smm import contracts, fetch_summaries, pipeline
from smm.fetch_raw import FetchError
from smm.paths import CONFIG, ROOT, config, deep_merge

ENV = {"FCC_USERNAME": "me@example.com", "FCC_API_TOKEN": "secret-token", "CENSUS_API_KEY": "census-key"}
FIXTURES = ROOT / "tests" / "fixtures"


# ---------------------------------------------------------------- paths and config overlay

def test_paths_follow_the_release_environment(tmp_path):
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(yaml.safe_dump({"fcc": {"as_of": "2025-12-31"}, "acs": {"vintage": 2024}}))
    env = {**os.environ, "SMM_RAW_FCC": str(tmp_path / "raw"), "SMM_PROCESSED": str(tmp_path / "proc"),
           "SMM_CONFIG_OVERLAY": str(overlay)}
    code = ("from smm.paths import RAW_FCC, PROCESSED, config; from smm.locations import LOCATIONS_DIR; c = config();"
            "print(RAW_FCC, PROCESSED, LOCATIONS_DIR, c['fcc']['as_of'], c['fcc']['residential_code'])")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout.split()
    assert out == [str(tmp_path / "raw"), str(tmp_path / "proc"), str(tmp_path / "raw" / "locations"), "2025-12-31", "R"]


def test_deep_merge_keeps_siblings():
    assert deep_merge({"a": {"b": 1, "c": 2}, "d": 3}, {"a": {"b": 9}}) == {"a": {"b": 9, "c": 2}, "d": 3}


# ---------------------------------------------------------------- releases

def test_backfill_pairs_each_fcc_release_with_what_was_out_then():
    assert pipeline.paired_sources(dt.date(2025, 6, 30)) == (2023, 2025, 2)
    assert pipeline.paired_sources(dt.date(2025, 12, 31)) == (2024, 2025, 4)
    with pytest.raises(pipeline.PipelineError, match="isn't an FCC as-of date"):
        pipeline.paired_sources(dt.date(2025, 7, 1))


def test_resolve_release_modes():
    cfg = config()
    c = pipeline.resolve_release("config", cfg)
    assert (c.fcc_as_of, c.mode, c.capacity) == (str(cfg["fcc"]["as_of"]), "config", True)
    b = pipeline.resolve_release("2025-12-31", cfg)
    assert (b.mode, b.capacity, b.acs_vintage, b.key) == ("backfill", False, 2024, "release=2025-12-31")
    latest = pipeline.resolve_release("latest", cfg, {"fcc": "2030-12-31", "acs": 2029, "ookla": (2030, 4)})
    assert latest.overlay() == {"fcc": {"as_of": "2030-12-31"}, "acs": {"vintage": 2029},
                                "ookla": {"year": 2030, "quarter": 4}}
    with pytest.raises(pipeline.PipelineError, match="--release takes"):
        pipeline.resolve_release("yesterday", cfg)


def test_new_release_is_written_into_weights_with_comments_kept():
    text = CONFIG.read_text()
    rel = pipeline.Release("2030-12-31", 2029, 2031, 1, "latest", True)
    new = pipeline.apply_release_to_weights(text, rel)
    old_cfg, new_cfg = yaml.safe_load(text), yaml.safe_load(new)
    assert new_cfg["fcc"]["as_of"] == "2030-12-31" and new_cfg["acs"]["vintage"] == 2029
    assert (new_cfg["ookla"]["year"], new_cfg["ookla"]["quarter"]) == (2031, 1)
    for k in ("fcc", "acs", "ookla"):
        old_cfg.pop(k), new_cfg.pop(k)
    assert old_cfg == new_cfg                      # nothing else moved
    assert new.count("\n") == text.count("\n")     # comments and layout kept
    assert "# the \"As of\" date of the FCC files" in new


def test_decide_picks_the_matrix():
    assert pipeline.decide("pull_request") == [{"release": "config", "mode": "config"}]
    assert pipeline.decide("workflow_dispatch", "", "") == [{"release": "latest", "mode": "latest"}]
    assert pipeline.decide("workflow_dispatch", "none", "2025-06-30, 2025-12-31") == [
        {"release": "2025-06-30", "mode": "backfill"}, {"release": "2025-12-31", "mode": "backfill"}]
    with pytest.raises(pipeline.PipelineError):
        pipeline.decide("workflow_dispatch", "none", "2025-07-01")


def test_decide_after_data_check_builds_only_when_something_is_new(tmp_path):
    f = tmp_path / "freshness.json"
    f.write_text(json.dumps({"status": "current"}))
    assert pipeline.decide("workflow_run", freshness_json=f) == []
    f.write_text(json.dumps({"status": "update_available"}))
    assert pipeline.decide("workflow_run", freshness_json=f) == [{"release": "latest", "mode": "latest"}]


# ---------------------------------------------------------------- staleness

def test_stale_sources():
    report = {"sources": [
        {"source": "fcc", "name": "FCC", "state": "current", "latest": "2025-06-30"},
        {"source": "acs", "name": "ACS", "state": "current", "latest": "2020-2024 5-year"},
        {"source": "ookla", "name": "Ookla", "state": "current", "latest": "2026 Q3"}]}
    assert pipeline.stale_sources(report, dt.date(2026, 7, 1)) == []
    stale = pipeline.stale_sources(report, dt.date(2027, 4, 15))
    assert [s.split(":")[0] for s in stale] == ["FCC", "ACS", "Ookla"]
    broken = {"sources": [{"source": "ookla", "name": "Ookla", "state": "error", "note": "timeout"}]}
    assert "couldn't reach" in pipeline.stale_sources(broken, dt.date(2026, 7, 1))[0]


def test_stale_celestrak(tmp_path):
    daily = tmp_path / "daily.csv"
    daily.write_text("date,listed\n2026-12-20,9000\n2026-12-21,9001\n")
    assert pipeline.stale_sources({}, dt.date(2026, 12, 23), daily) == []
    assert "CelesTrak" in pipeline.stale_sources({}, dt.date(2026, 12, 28), daily)[0]


# ---------------------------------------------------------------- FCC summary downloads

def summary_listing(per_state_lists=True):
    """Shaped like the FCC's listing for the 2026-06-30 release."""
    rows = [
        {"file_id": "g1", "category": "Summary", "subcategory": "Summary by Geography Type - Other Geographies",
         "technology_type": "Fixed Broadband", "file_type": "csv",
         "file_name": "bdc_us_fixed_broadband_summary_by_geography_J26_22dec2026"},
        {"file_id": "m1", "category": "Summary", "subcategory": "Summary by Geography Type - Other Geographies",
         "technology_type": "Mobile Broadband", "file_type": "csv",
         "file_name": "bdc_us_mobile_broadband_summary_by_geography_J26_22dec2026"},
        {"file_id": "p1", "category": "Summary", "subcategory": "Provider Summary by Geography Type",
         "file_type": "csv", "file_name": "bdc_us_provider_summary_by_geography_J26_22dec2026"},
        {"file_id": "p2", "category": "Summary", "subcategory": "Provider Summary", "technology_type": "Fixed Broadband",
         "file_type": "csv", "file_name": "bdc_us_provider_summary_fixed_J26_22dec2026"},
        {"file_id": "s1", "category": "State", "subcategory": "Location Coverage", "technology_type": "Fixed Broadband",
         "state_fips": "53", "file_type": "csv", "file_name": "bdc_53_Cable_fixed_broadband_J26_22dec2026"},
    ]
    for fips in ("42", "08"):
        rows.append({"file_id": f"pl{fips}", "category": "Summary",
                     "subcategory": "Summary by Geography Type - Census Place", "technology_type": "Fixed Broadband",
                     "state_fips": fips, "file_type": "csv",
                     "file_name": f"bdc_{fips}_fixed_broadband_summary_by_geography_place_J26_22dec2026"})
    if per_state_lists:
        rows += [{"file_id": f"l{fips}", "category": "State", "subcategory": "Provider List", "state_fips": fips,
                  "file_type": "csv", "file_name": f"bdc_{fips}_provider_list_J26_22dec2026"} for fips in ("53", "13")]
    else:
        rows.append({"file_id": "lus", "category": "State", "subcategory": "Provider List", "file_type": "csv",
                     "file_name": "bdc_us_provider_list_J26_22dec2026"})
    return rows


def test_pick_summary_files():
    picked = fetch_summaries.pick_summary_files(summary_listing())
    assert {k: [r["file_id"] for r in v] for k, v in picked.items()} == {
        "geo_summary": ["g1"], "provider_summary": ["p1"], "provider_list": ["l53", "l13"]}
    picked = fetch_summaries.pick_summary_files(summary_listing(per_state_lists=False))
    assert [r["file_id"] for r in picked["provider_list"]] == ["lus"]


def test_pick_summary_files_fails_loudly_when_renamed():
    rows = [r for r in summary_listing() if r["file_id"] != "p1"]
    with pytest.raises(FetchError, match="no file for provider_summary.*bdc_us_provider_summary_fixed"):
        fetch_summaries.pick_summary_files(rows)


def zip_of(name, text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name + ".csv", text)
    return buf.getvalue()


def fake_fcc(calls, rows=None, as_of=str(config()["fcc"]["as_of"])):
    rows = rows or summary_listing()

    def handler(req):
        calls.append(req)
        if req.headers.get("hash_value") != "secret-token":
            return httpx.Response(401)
        p = req.url.path
        if p.endswith("/listAsOfDates"):
            return httpx.Response(200, json={"data": [{"data_type": "availability", "as_of_date": as_of}]})
        if "/listAvailabilityData/" in p:
            return httpx.Response(200, json={"data": rows})
        fid = p.rsplit("/", 1)[-1]
        row = next(r for r in rows if r["file_id"] == fid)
        body = "provider_id,x\n1,shared\n" if fid.startswith("l") else ""
        return httpx.Response(200, content=zip_of(row["file_name"], f"provider_id,x\n{fid},1\n" + body[len("provider_id,x\n"):]))
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_summaries_saves_the_names_the_loader_reads(tmp_path, capsys):
    calls = []
    fetch_summaries.fetch_summaries(config(), ENV, fake_fcc(calls), root=tmp_path, pause=0)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "geo_summary.csv", "geo_summary.source.json", "provider_list.csv", "provider_list.source.json",
        "provider_summary.csv", "provider_summary.source.json"]
    assert (tmp_path / "geo_summary.csv").read_text() == "provider_id,x\ng1,1\n"
    assert not [c for c in calls if c.url.path.endswith(("/m1", "/p2", "/pl42"))]
    # the per-state provider lists are joined, with the row both states list kept once
    assert (tmp_path / "provider_list.csv").read_text() == "provider_id,x\nl53,1\n1,shared\nl13,1\n"
    assert json.loads((tmp_path / "provider_list.source.json").read_text())["file_id"] == "l53,l13"
    assert not list(tmp_path.glob("*.zip")) and not list(tmp_path.glob("*.part"))
    assert "secret-token" not in capsys.readouterr().out
    # same FCC files: nothing downloaded again
    calls2 = []
    fetch_summaries.fetch_summaries(config(), ENV, fake_fcc(calls2), root=tmp_path, pause=0)
    assert not [c for c in calls2 if "downloadFile" in c.url.path]
    # a revised FCC file (new id) replaces the old one
    rows = copy.deepcopy(summary_listing())
    rows[0]["file_id"] = "g9"
    calls3 = []
    fetch_summaries.fetch_summaries(config(), ENV, fake_fcc(calls3, rows), root=tmp_path, pause=0)
    assert [c.url.path.rsplit("/", 1)[-1] for c in calls3 if "downloadFile" in c.url.path] == ["g9"]


def test_fetch_summaries_checks_the_release(tmp_path):
    with pytest.raises(FetchError, match=f"no availability release as of {config()['fcc']['as_of']}"):
        fetch_summaries.fetch_summaries(config(), ENV, fake_fcc([], as_of="2020-12-31"), root=tmp_path, pause=0)


# ---------------------------------------------------------------- contracts and schema drift

REAL_CONTRACTS = contracts.load_contracts()


def small_contracts(min_rows=1):
    full = REAL_CONTRACTS
    out = {k: copy.deepcopy(full[k]) for k in ("fcc_geo_summary", "fcc_provider_summary", "fcc_provider_list")}
    for spec in out.values():
        spec["min_rows"] = min_rows
    out["fcc_geo_summary"]["values"] = {"geography_type": ["fcc.geography_type_county"],
                                        "technology": ["fcc.terrestrial_technology_label"]}
    out["fcc_geo_summary"]["required"] = ["geography_type", "geography_id", "biz_res", "technology", "total_units"]
    return out


def copy_fixtures(raw):
    raw.mkdir(parents=True, exist_ok=True)
    for name in ("geo_summary", "provider_summary", "provider_list"):
        (raw / f"{name}.csv").write_text((FIXTURES / f"{name}.csv").read_text())


def test_config_values():
    cfg = config()
    assert contracts.config_values(cfg, ["fcc.residential_code", "61"]) == ["R", "61"]
    assert set(contracts.config_values(cfg, ["competition.technology_labels.*"])) >= {"Cable", "Fiber"}


def test_the_real_contracts_name_real_settings():
    cfg = config()
    for name, spec in contracts.load_contracts().items():
        assert spec["required"], name
        for col, keys in (spec.get("values") or {}).items():
            vals = contracts.config_values(cfg, keys)
            assert vals and all(v not in keys or v.isdigit() for v in vals), (name, col, vals)


def test_fixtures_pass_their_contracts(tmp_path):
    copy_fixtures(tmp_path / "fcc")
    findings, fps = contracts.check_all(config(), raw_fcc=tmp_path / "fcc", include_capacity=False,
                                        contracts=small_contracts())
    assert findings == []
    assert fps["fcc_geo_summary"]["rows"] == 14 and fps["fcc_provider_list"]["files"] == 1


def test_a_renamed_column_and_label_are_errors(tmp_path):
    raw = tmp_path / "fcc"
    copy_fixtures(raw)
    geo = (raw / "geo_summary.csv").read_text().replace("total_units", "units_total").replace("Any Terrestrial", "Terrestrial (any)")
    (raw / "geo_summary.csv").write_text(geo)
    findings, _ = contracts.check_all(config(), raw_fcc=raw, include_capacity=False, contracts=small_contracts())
    kinds = {(f["kind"], f["level"]) for f in findings}
    assert ("missing_column", "error") in kinds and ("missing_value", "error") in kinds
    assert "Terrestrial (any)" in contracts.summarize(findings)


def test_a_short_or_missing_file_is_an_error(tmp_path):
    raw = tmp_path / "fcc"
    copy_fixtures(raw)
    (raw / "provider_list.csv").unlink()
    findings, _ = contracts.check_all(config(), raw_fcc=raw, include_capacity=False, contracts=small_contracts(min_rows=50))
    assert {f["kind"] for f in findings} == {"row_count", "missing_file"}
    assert all(f["level"] == "error" for f in findings)


def test_a_quote_deep_in_a_file_is_read(tmp_path):
    rows = ["provider_id,brand_name,technology"] + [f"{i},Plain Net,10" for i in range(30000)]
    rows.append('5,"Fusion Cloud Services, Inc.",61')
    f = tmp_path / "loc.csv"
    f.write_text("\n".join(rows) + "\n")
    spec = {"path": str(f), "format": "csv", "required": ["brand_name"], "values": {"technology": ["61"]}}
    findings, fp = contracts.check_source("loc", spec, config(), [f], duckdb.connect())
    assert findings == [] and fp["rows"] == 30001


def test_schema_drift_against_the_previous_release(tmp_path):
    raw = tmp_path / "fcc"
    copy_fixtures(raw)
    _, before = contracts.check_all(config(), raw_fcc=raw, include_capacity=False, contracts=small_contracts())
    geo = (raw / "geo_summary.csv").read_text().splitlines()
    rows = [",".join(r.split(",")[:7] + [r.split(",")[8], "new" if i == 0 else "x"]) for i, r in enumerate(geo)]
    (raw / "geo_summary.csv").write_text("\n".join(rows) + "\n")      # drops speed_02_02, adds a column
    findings, _ = contracts.check_all(config(), raw_fcc=raw, include_capacity=False, previous=before,
                                      contracts=small_contracts())
    drift = {f["kind"]: f["level"] for f in findings}
    assert drift == {"new_column": "notice", "removed_column": "warning"}


def test_a_required_column_gone_since_last_release_is_an_error():
    prev = {"columns": [["a", "VARCHAR"], ["b", "BIGINT"]]}
    cur = {"columns": [["a", "VARCHAR"], ["b", "VARCHAR"]]}
    assert pipeline.contracts.schema_drift("s", prev, {"columns": [["a", "VARCHAR"]]}, ["b"])[0]["level"] == "error"
    assert contracts.schema_drift("s", prev, cur, ["b"])[0] == {
        "source": "s", "level": "warning", "kind": "type_change", "message": "Inferred types changed: b BIGINT -> VARCHAR"}


# ---------------------------------------------------------------- outputs

def write_parquet(path: Path, sql: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.sql(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


def fake_processed(processed: Path, tiers=None):
    tiers = tiers or {"Push": 600, "Grow": 1000, "Low priority": 1620}
    values = ", ".join(f"('{i:05d}', '{t}')" for i, t in enumerate(t for t, n in tiers.items() for _ in range(n)))
    write_parquet(processed / "county_score_v1.parquet", f"SELECT * FROM (VALUES {values}) AS t(county_fips, tier)")
    write_parquet(processed / "county_competitors.parquet", "SELECT '06037' AS county_fips, 1.2 AS competitive_pressure")
    write_parquet(processed / "locations_wa.parquet",
                  "SELECT 'L1' AS location_id, '8828' AS h3_res8, true AS residential")
    write_parquet(processed / "bead_locations.parquet", "SELECT 'L1' AS location_id")
    write_parquet(processed / "ookla_tiles_us.parquet", "SELECT '0231' AS quadkey")


def test_only_allowlisted_outputs_are_published(tmp_path):
    fake_processed(tmp_path / "p")
    out = tmp_path / "out"
    out.mkdir()
    outputs, stats = pipeline.publishable(tmp_path / "p", out, ["WA"])
    assert sorted(p.name for p in out.iterdir()) == ["county_competitors.parquet", "county_score.parquet"]
    assert stats == {"tiers": {"Push": 600, "Grow": 1000, "Low priority": 1620}, "counties": 3220,
                     "residential_locations": {"WA": 1}}
    assert all(o["content_hash"] and o["rows"] for o in outputs)


def test_a_location_id_column_never_leaves(tmp_path):
    write_parquet(tmp_path / "p" / "hex_capacity.parquet", "SELECT 'L1' AS location_id")
    (tmp_path / "out").mkdir()
    with pytest.raises(pipeline.PipelineError, match="must never be published"):
        pipeline.publishable(tmp_path / "p", tmp_path / "out", [])
    assert not list((tmp_path / "out").iterdir())


def test_content_hash_ignores_row_order(tmp_path):
    write_parquet(tmp_path / "a.parquet", "SELECT * FROM (VALUES (1, 'x'), (2, 'y')) t(a, b)")
    write_parquet(tmp_path / "b.parquet", "SELECT * FROM (VALUES (2, 'y'), (1, 'x')) t(a, b)")
    con = duckdb.connect()
    assert pipeline.table_hash(con, tmp_path / "a.parquet") == pipeline.table_hash(con, tmp_path / "b.parquet")


def test_quality_checks():
    prev = {"stats": {"counties": 3220, "tiers": {"Push": 600, "Grow": 1000}, "residential_locations": {"WA": 3_000_000}}}
    ok = {"counties": 3221, "tiers": {"Push": 640, "Grow": 990}, "residential_locations": {"WA": 3_100_000}}
    assert pipeline.quality_checks(ok, prev) == []
    bad = {"counties": 2900, "tiers": {"Push": 300, "Grow": 990}, "residential_locations": {"WA": 2_000_000}}
    found = {(f["kind"], f["level"]) for f in pipeline.quality_checks(bad, prev)}
    assert found == {("row_count", "error"), ("row_count", "warning"), ("tier_swing", "warning")}


def test_bead_share_over_100_percent_stops_the_build(tmp_path):
    """A county with terrestrial BEAD awards for more than all its unserved homes is an error, not a warning."""
    import json

    (tmp_path / "p").mkdir()
    write_parquet(tmp_path / "p" / "county_capacity.parquet",
                  "SELECT * FROM (VALUES ('53063', 'Push', 'Hold', 0.42, true), ('53019', 'Low priority', "
                  "'Low priority', 1.42, true)) t(county_fips, tier_v1, tier, bead_terrestrial_share, window_closing)")
    (tmp_path / "p" / "capacity_meta.json").write_text(json.dumps(
        {"bead": {"WA": {"awards": 10, "terrestrial_matched": 8, "terrestrial_at_served": 3}}}))
    (tmp_path / "out").mkdir()
    _, stats = pipeline.publishable(tmp_path / "p", tmp_path / "out", [])
    assert (stats["window_closing"], stats["bead_share_over_1"]) == (2, 1)
    assert stats["bead_terrestrial_at_served"] == {"WA": [3, 8]}
    found = [f for f in pipeline.quality_checks(stats, None) if f["kind"] == "bead_share"]
    assert len(found) == 1 and found[0]["level"] == "error"
    assert pipeline.quality_checks(stats | {"bead_share_over_1": 0}, None)[0]["kind"] == "row_count"   # no counties
    report = pipeline.report_markdown({"release": "2026-06-30", "mode": "config", "status": "built", "stats": stats,
                                       "sources": {"fcc_as_of": "2026-06-30", "acs_vintage": "2020-2024 5-year",
                                                   "ookla_quarter": "2026 Q2"}})
    assert "Window closing: 2 counties. Terrestrial BEAD award homes the FCC map already lists" in report
    assert "WA 3 of 8" in report


def test_tier_movers():
    before = {"1": ("A", "Push"), "2": ("B", "Grow"), "3": ("C", "Grow"), "4": ("D", "Low priority")}
    after = {"1": ("A", "Hold"), "2": ("B", "Push"), "3": ("C", "Push"), "4": ("D", "Low priority")}
    mv = pipeline.tier_movers(before, after)
    assert mv["changed"] == 3 and mv["moves"] == {"Grow -> Push": 2, "Push -> Hold": 1}
    assert mv["examples"]["Grow -> Push"] == ["B", "C"]


# ---------------------------------------------------------------- one release, end to end (steps faked)

@pytest.fixture
def faked_steps(monkeypatch, tmp_path):
    """Steps that write what the real ones would, without downloads. Returns the list of steps run."""
    ran = []

    def module(self, name, *args, required=True):
        ran.append(" ".join([name, *args]))
        raw = Path(self.env["SMM_RAW_FCC"])
        processed = Path(self.env["SMM_PROCESSED"])
        if name == "fetch_summaries":
            copy_fixtures(raw)
        if name == "score_v1":
            fake_processed(processed)
        self.log.append({"step": name, "status": "ok", "seconds": 0})
        return True

    monkeypatch.setattr(pipeline.Runner, "module", module)
    monkeypatch.setattr(pipeline.Runner, "command", lambda self, label, argv, required=True: ran.append(label) or True)
    monkeypatch.setattr(pipeline, "fetch_ookla", lambda cfg: None)
    monkeypatch.setattr(pipeline, "celestrak_latest", lambda: "2026-12-28")
    monkeypatch.setattr(pipeline, "code_version", lambda: "code1")
    monkeypatch.setattr(pipeline, "git_sha", lambda: "abc123")
    monkeypatch.setattr(pipeline, "read_site_tiers", lambda: {})
    monkeypatch.setattr(pipeline.contracts, "load_contracts", lambda: small_contracts())
    # keep the ookla and bead inputs out of the hash: they're shared folders on a real machine
    real_collect = pipeline.collect_inputs
    monkeypatch.setattr(pipeline, "collect_inputs",
                        lambda raw_fcc, cfg, capacity=False: [i for i in real_collect(raw_fcc, cfg, capacity)
                                                              if i["name"].startswith("raw/")])
    return ran


def test_a_backfill_release_builds_its_own_partition(faked_steps, tmp_path):
    rel = pipeline.resolve_release("2025-12-31", config())
    m = pipeline.run_release(rel, dict(ENV), builds=tmp_path / "builds", work_root=tmp_path / "build")
    assert m["status"] == "built" and m["sources"]["acs_vintage"] == "2020-2024 5-year"
    assert faked_steps == ["fetch_summaries", "ingest_acs", "ingest_acs --pre-starlink", "build_county_base",
                           "ingest_ookla", "ookla_county", "competitors", "score_v1", "sanity_v1"]
    out = tmp_path / "build" / "release=2025-12-31" / "out"
    assert sorted(p.name for p in out.iterdir()) == ["county_competitors.parquet", "county_score.parquet",
                                                     "manifest.json", "report.md"]
    overlay = yaml.safe_load((tmp_path / "build" / "release=2025-12-31" / "overlay.yaml").read_text())
    assert overlay["fcc"]["as_of"] == "2025-12-31" and overlay["ookla"] == {"year": 2025, "quarter": 4}
    assert [i["name"] for i in m["inputs"]] == ["raw/fcc/geo_summary.csv", "raw/fcc/provider_list.csv",
                                                "raw/fcc/provider_summary.csv"]
    assert set(m["fingerprints"]) == {"fcc_geo_summary", "fcc_provider_summary", "fcc_provider_list"}
    assert "No capacity model" in (out / "report.md").read_text()


def test_the_same_inputs_are_not_built_twice(faked_steps, tmp_path):
    rel = pipeline.resolve_release("2025-12-31", config())
    builds = tmp_path / "builds"
    first = pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build")
    pipeline.place_partition(tmp_path / "build" / rel.key / "out", builds)
    pipeline.write_index(builds)
    faked_steps.clear()
    again = pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build")
    assert again["status"] == "unchanged" and again["input_key"] == first["input_key"]
    assert "score_v1" not in faked_steps
    forced = pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build", force=True)
    assert forced["status"] == "built"
    with open(builds / "index.csv") as fh:
        row = next(csv.DictReader(fh))
    assert row["release"] == "2025-12-31" and row["push"] == "600" and row["counties"] == "3220"


def test_a_broken_contract_stops_before_the_build_and_writes_the_alert(faked_steps, tmp_path, monkeypatch):
    def broken(self, name, *args, required=True):
        faked_steps.append(name)
        if name == "fetch_summaries":
            raw = Path(self.env["SMM_RAW_FCC"])
            copy_fixtures(raw)
            (raw / "geo_summary.csv").write_text((raw / "geo_summary.csv").read_text().replace("technology", "tech"))
        return True
    monkeypatch.setattr(pipeline.Runner, "module", broken)
    rel = pipeline.resolve_release("2025-12-31", config())
    with pytest.raises(pipeline.PipelineError, match="broke its contract"):
        pipeline.run_release(rel, dict(ENV), work_root=tmp_path / "build")
    assert faked_steps == ["fetch_summaries"]
    alert = (tmp_path / "build" / "alert.md").read_text()
    assert "Missing required columns ['technology']" in alert
    report = (tmp_path / "build" / rel.key / "out" / "report.md").read_text()
    assert "### Why it stopped" in report and "broke its contract" in report
    out = tmp_path / "build" / rel.key / "out"
    assert (out / "FAILED").exists() and json.loads((out / "manifest.json").read_text())["status"] == "failed"
    with pytest.raises(pipeline.PipelineError, match="isn't a finished build"):
        pipeline.place_partition(out, tmp_path / "builds")


def test_an_unexpected_crash_still_writes_the_report_and_alert(faked_steps, tmp_path, monkeypatch):
    def boom(cfg):
        raise SystemExit("data/raw/fcc/locations/WA is missing")
    monkeypatch.setattr(pipeline, "fetch_ookla", boom)
    rel = pipeline.resolve_release("2025-12-31", config())
    with pytest.raises(pipeline.PipelineError, match="after step fetch Ookla tiles with SystemExit"):
        pipeline.run_release(rel, dict(ENV), work_root=tmp_path / "build")
    report = (tmp_path / "build" / rel.key / "out" / "report.md").read_text()
    assert "locations/WA is missing" in report and "| fetch Ookla tiles | failed |" in report
    assert (tmp_path / "build" / "alert.md").exists()


def test_drift_is_compared_with_the_previous_release(faked_steps, tmp_path):
    builds = tmp_path / "builds"
    older = pipeline.resolve_release("2025-06-30", config())
    pipeline.run_release(older, dict(ENV), builds=builds, work_root=tmp_path / "build")
    pipeline.place_partition(tmp_path / "build" / older.key / "out", builds)
    prev = pipeline.previous_manifest(builds, "2025-12-31")
    assert prev["release"] == "2025-06-30"
    m = pipeline.run_release(pipeline.resolve_release("2025-12-31", config()), dict(ENV), builds=builds,
                             work_root=tmp_path / "build")
    assert m["previous_build"] == prev["built_at"] and m["findings"] == []


def test_the_latest_release_runs_capacity_export_and_checks(faked_steps, tmp_path, monkeypatch):
    weights = tmp_path / "weights.yaml"
    weights.write_text(CONFIG.read_text())
    monkeypatch.setattr(pipeline, "CONFIG", weights)
    monkeypatch.setattr(pipeline, "unzip_locations", lambda *a: None)
    rel = pipeline.resolve_release("latest", config(), {"fcc": "2030-12-31", "acs": 2029, "ookla": (2030, 4)})
    m = pipeline.run_release(rel, dict(ENV), work_root=tmp_path / "build", checks=True)
    assert m["status"] == "built" and m["capacity_states"] == [s.upper() for s in config()["capacity"]["states"]]
    assert m["sources"]["celestrak_snapshot"] == "2026-12-28"
    for step in ("fetch_raw fcc", "fetch_raw bead", "locations", "capacity", "export_site", "sensitivity --write",
                 "freshness --write", "pytest", "mcp_eval"):
        assert step in faked_steps, step
    assert yaml.safe_load(weights.read_text())["fcc"]["as_of"] == "2030-12-31"
    assert m["checks"] == {"unit tests": "passed", "MCP eval": "passed"}


def test_credentials_are_checked_first(faked_steps, tmp_path):
    rel = pipeline.resolve_release("2025-12-31", config())
    with pytest.raises(pipeline.PipelineError, match="Set FCC_USERNAME"):
        pipeline.run_release(rel, {}, work_root=tmp_path / "build")
    no_census = {k: v for k, v in ENV.items() if k != "CENSUS_API_KEY"}
    with pytest.raises(pipeline.PipelineError, match="Set CENSUS_API_KEY"):
        pipeline.run_release(rel, no_census, work_root=tmp_path / "build")
    assert faked_steps == []
    report = (tmp_path / "build" / rel.key / "out" / "report.md").read_text()
    assert "stopped before the sources were checked" in report and "Every source matched" not in report
    plan = pipeline.run_release(rel, no_census, work_root=tmp_path / "build", dry=True)   # a plan needs no key
    assert plan["status"] == "planned"


def test_a_plan_downloads_and_builds_nothing(faked_steps, tmp_path):
    m = pipeline.run_release(pipeline.resolve_release("config", config()), dict(ENV), work_root=tmp_path / "build",
                             dry=True)
    assert m["status"] == "planned"
    assert faked_steps == ["fetch_summaries --list", "fetch_raw fcc --list"]


# ---------------------------------------------------------------- the workflow

def test_rebuild_workflow_wiring():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "rebuild.yml").read_text())
    on = wf[True] if True in wf else wf["on"]
    assert on["workflow_run"]["workflows"] == ["data-check"]
    assert set(on["workflow_dispatch"]["inputs"]) == {"release", "backfill", "force"}
    assert set(wf["jobs"]) == {"decide", "build", "publish", "propose", "alert"}
    assert wf["permissions"] == {"contents": "read"}
    build = wf["jobs"]["build"]
    assert build["strategy"]["max-parallel"] == 1
    run_step = next(s for s in build["steps"] if s.get("id") == "build")
    assert "--lean" in run_step["run"] and set(run_step["env"]) >= {"FCC_USERNAME", "FCC_API_TOKEN", "CENSUS_API_KEY"}
    text = (ROOT / ".github" / "workflows" / "rebuild.yml").read_text()
    assert "actions/cache" not in text                     # raw FCC files are never cached
    uploads = [s for j in wf["jobs"].values() for s in j.get("steps", []) if "upload-artifact" in str(s.get("uses"))]
    assert not any("raw" in str(s["with"]["path"]) for s in uploads)


def test_acs_retries_a_census_timeout():
    from smm import ingest_acs
    tries = []

    def handler(req):
        tries.append(req)
        if len(tries) < 3:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, json=[["NAME"], ["x"]])
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert ingest_acs.get(client, "https://api.census.gov/data/2024/acs/acs5", waits=(0, 0)).json() == [["NAME"], ["x"]]
    assert len(tries) == 3
    with pytest.raises(httpx.ReadTimeout):
        ingest_acs.get(httpx.Client(transport=httpx.MockTransport(
            lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=r)))), "https://x", waits=(0,))


# ---------------------------------------------------------------- review fixes

@pytest.mark.parametrize("status", [302, 400, 503])
def test_a_census_error_never_shows_the_key(status):
    from smm import ingest_acs
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, headers={"location": "/x"})))
    with pytest.raises(httpx.HTTPStatusError) as e:
        ingest_acs.get(client, "https://api.census.gov/data/2024/acs/acs5", waits=(), params={"key": "SECRET123"})
    assert str(status) in str(e.value) and "SECRET123" not in str(e.value)


def test_reports_and_alerts_redact_credentials(faked_steps, tmp_path, monkeypatch):
    def boom(cfg):
        raise RuntimeError("token tok-123456 at https://x/y?for=a&key=other-key")
    monkeypatch.setattr(pipeline, "fetch_ookla", boom)
    rel = pipeline.resolve_release("2025-12-31", config())
    with pytest.raises(pipeline.PipelineError) as e:
        pipeline.run_release(rel, {**ENV, "FCC_API_TOKEN": "tok-123456"}, work_root=tmp_path / "build")
    out = tmp_path / "build" / rel.key / "out"
    for text in (str(e.value), (tmp_path / "build" / "alert.md").read_text(), (out / "report.md").read_text(),
                 (out / "manifest.json").read_text()):
        assert "tok-123456" not in text and "other-key" not in text and "key=***" in text


def test_a_step_tail_is_redacted():
    log = []
    run = pipeline.Runner({**os.environ, "CENSUS_API_KEY": "SECRET123"}, log)
    run.command("leak", [sys.executable, "-c", "print('SECRET123'); raise SystemExit(1)"], required=False)
    assert log[0]["tail"] == ["***"]


def test_an_unmerged_latest_build_is_built_again(faked_steps, tmp_path, monkeypatch):
    weights, builds = tmp_path / "weights.yaml", tmp_path / "builds"
    weights.write_text(CONFIG.read_text())
    monkeypatch.setattr(pipeline, "CONFIG", weights)
    monkeypatch.setattr(pipeline, "unzip_locations", lambda *a: None)
    rel = pipeline.resolve_release("latest", config(), {"fcc": "2030-12-31", "acs": 2029, "ookla": (2030, 4)})
    pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build")
    pipeline.place_partition(tmp_path / "build" / rel.key / "out", builds)
    merged = weights.read_text()
    weights.write_text(CONFIG.read_text())   # main still names the old release
    again = pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build")
    assert again["status"] == "built"
    weights.write_text(merged)
    after = pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build")
    assert after["status"] == "unchanged"


def test_a_backfill_does_not_replace_a_capacity_build(faked_steps, tmp_path):
    builds = tmp_path / "builds"
    rel = pipeline.resolve_release("2025-12-31", config())
    published = builds / "releases" / rel.key
    published.mkdir(parents=True)
    (published / "manifest.json").write_text(json.dumps({"release": rel.fcc_as_of, "capacity_states": ["WA"]}))
    with pytest.raises(pipeline.PipelineError, match="already published with the capacity model"):
        pipeline.run_release(rel, dict(ENV), builds=builds, work_root=tmp_path / "build", force=True)
    assert faked_steps == []


def test_celestrak_counts_are_part_of_the_input_key(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "ROOT", tmp_path)
    cfg = config()
    shells = tmp_path / cfg["capacity"]["latitude"]["shells_file"]
    shells.parent.mkdir(parents=True)
    raw = tmp_path / "work" / "raw" / "fcc"
    raw.mkdir(parents=True)
    keys = []
    for counts in ("1", "2"):
        shells.write_text(counts)
        keys.append(pipeline.input_key(pipeline.collect_inputs(raw, cfg, True), cfg, "code1"))
    assert keys[0] != keys[1]
    assert pipeline.collect_inputs(raw, cfg) == []


def test_a_first_fcc_refusal_is_tried_once_more(tmp_path):
    seen = {"n": 0}
    inner = fake_fcc([])

    def handler(req):
        if req.url.path.endswith("/listAsOfDates"):
            seen["n"] += 1
            if seen["n"] == 1:
                return httpx.Response(403)
        return inner._transport.handle_request(req)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetch_summaries.fetch_summaries(config(), ENV, client, root=tmp_path, pause=0)
    assert seen["n"] == 2 and (tmp_path / "geo_summary.csv").exists()
    always = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(FetchError, match="refused the list of release dates .HTTP 403"):
        fetch_summaries.fetch_summaries(config(), ENV, always, root=tmp_path, pause=0)


def test_hold_counties_are_counted_once():
    stats = {"tiers": {"Push": 10, "Grow": 8, "Low priority": 5}, "hold_from": {"Push": 3, "Grow": 1}}
    assert pipeline.shown_tiers(stats) == {"Push": 7, "Grow": 7, "Low priority": 5, "Hold": 4}
    assert pipeline.shown_tiers({"tiers": {"Push": 2}}) == {"Push": 2}


def test_a_failed_release_lookup_writes_the_alert(tmp_path, monkeypatch):
    def refused(cfg, env):
        raise RuntimeError("HTTP 403")
    monkeypatch.setattr(pipeline, "newest_releases", refused)
    monkeypatch.setattr(pipeline, "BUILD_DIR", tmp_path)
    assert pipeline.main(["run", "--release", "latest"]) == 1
    assert "Couldn't look up the newest releases (RuntimeError): HTTP 403" in (tmp_path / "alert.md").read_text()
