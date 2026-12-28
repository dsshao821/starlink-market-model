"""The site map's zoom picker (site/components/mapAreas.js), checked with node against the committed outlines.
Skipped where node isn't installed; GitHub's runners have it."""
import json
import shutil
import subprocess

import pytest

from smm.mcp_data import REGIONS
from smm.paths import ROOT

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture(scope="module")
def areas():
    out = subprocess.run([NODE, str(ROOT / "tests" / "js" / "map_areas_check.mjs"), str(ROOT)],
                         capture_output=True, text=True, check=True, timeout=120)
    return json.loads(out.stdout)


def test_regions_match_the_census_regions_the_mcp_server_uses(areas):
    for region in ("Northeast", "Midwest", "South", "West"):
        js = {code for _, code, _, r in areas["states"] if r == region}
        assert js == set(REGIONS[region]), region


def test_every_state_on_the_map_can_be_picked(areas):
    picked = {o["value"].split(":")[1] for o in areas["options"] if o["value"].startswith("state:")}
    assert set(areas["prefixes"]) <= picked


def test_picker_order_is_region_then_its_states(areas):
    opts = areas["options"]
    assert opts[0] == {"value": "all", "label": "All of the US", "group": None}
    west = [o for o in opts if o["group"] == "West"]
    assert west[0]["value"] == "region:West" and west[1]["label"] == "Alaska"
    assert [o["label"] for o in opts if o["group"] == "Territory"] == ["Puerto Rico"]


def test_bounds_frame_each_area(areas):
    b = areas["bounds"]
    assert b["all"] is None
    for value, box in b.items():
        if value == "all":
            continue
        (w, n), (e, s) = box
        assert w < e and s < n, value
    # Washington sits inside the West's box, and the West's box leaves out the Alaska and Hawaii insets
    (ww, wn), (we, ws) = b["state:53"]
    (rw, rn), (re_, rs) = b["region:West"]
    assert rw <= ww and we <= re_ and rs <= ws and wn <= rn
    (aw, an), (ae, as_) = b["state:02"]
    assert as_ < rs   # the Alaska inset is drawn below the lower 48
    # a tiny area still gets some room around it
    (dw, dn), (de, ds) = b["state:11"]
    assert de - dw >= 0.3 and dn - ds >= 0.3
