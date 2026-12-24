"""Weekend 7: write a territory list shaped like a CRM import to a CSV file.

The MCP tool export_territory_list returns the same rows as text, up to 500. This has no limit.

    python -m smm.territory --state WA --tier Push --out territories_wa_push.csv
    python -m smm.territory --region South
    python -m smm.territory --state GA --level hex
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from smm.mcp_data import TERRITORY_COLUMNS, AreaError, Model


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Territory list (CRM import shape) as CSV.")
    ap.add_argument("--state")
    ap.add_argument("--region", help="Census region or division, such as West or Pacific")
    ap.add_argument("--tier")
    ap.add_argument("--level", default="county", choices=["county", "hex"])
    ap.add_argument("--out", type=Path, help="file to write; default: territories_<scope>_<tier>_<level>.csv")
    args = ap.parse_args(argv)
    m = Model.load()
    try:
        filters, rows = m.territory_rows(args.state, args.region, args.tier, args.level, max_rows=None)
    except AreaError as e:
        print(e, file=sys.stderr)
        return 1
    out = args.out or Path("_".join(str(x) for x in ("territories", filters["scope"], filters["tier"] or "all",
                                                       filters["level"])).lower().replace(" ", "_") + ".csv")
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=TERRITORY_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} territories to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
