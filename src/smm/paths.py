"""Where the pipeline reads and writes, and the config it runs with.

Three environment variables let the automated rebuild (smm.pipeline) give each FCC release its own
folders and settings without changing any step. Unset, everything is where it always was:

- SMM_RAW_FCC         the FCC files (default data/raw/fcc)
- SMM_PROCESSED       intermediate and output parquet files (default data/processed)
- SMM_CONFIG_OVERLAY  a YAML file merged over config/weights.yaml, e.g. a release's fcc.as_of
"""
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).resolve() if value else default


RAW_FCC = _env_path("SMM_RAW_FCC", ROOT / "data" / "raw" / "fcc")
RAW_OOKLA = ROOT / "data" / "raw" / "ookla"
RAW_GEO = ROOT / "data" / "raw" / "geo"
PROCESSED = _env_path("SMM_PROCESSED", ROOT / "data" / "processed")
SQL = ROOT / "sql"
CT_CROSSWALK = ROOT / "data" / "reference" / "ct_cou_to_cousub_crosswalk.txt"
CONFIG = ROOT / "config" / "weights.yaml"


def deep_merge(base: dict, over: dict) -> dict:
    """base with over's values on top; nested dicts merge, everything else is replaced."""
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def config() -> dict:
    cfg = yaml.safe_load(CONFIG.read_text())
    overlay = os.environ.get("SMM_CONFIG_OVERLAY")
    if overlay:
        cfg = deep_merge(cfg, yaml.safe_load(Path(overlay).read_text()) or {})
    return cfg
