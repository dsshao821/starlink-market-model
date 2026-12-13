from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RAW_FCC = ROOT / "data" / "raw" / "fcc"
RAW_OOKLA = ROOT / "data" / "raw" / "ookla"
RAW_GEO = ROOT / "data" / "raw" / "geo"
PROCESSED = ROOT / "data" / "processed"
SQL = ROOT / "sql"
CT_CROSSWALK = ROOT / "data" / "reference" / "ct_cou_to_cousub_crosswalk.txt"
CONFIG = ROOT / "config" / "weights.yaml"


def config() -> dict:
    return yaml.safe_load(CONFIG.read_text())
