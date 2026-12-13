"""Ookla fixed-broadband speed tiles for the US -> data/processed/ookla_tiles_us.parquet.

The quarterly global file (~360 MB) is downloaded once from the public S3 bucket over plain
HTTPS, so no AWS account or DuckDB extension is needed, then filtered to boxes around the
50 states, DC and Puerto Rico. The boxes also catch some Canadian and Mexican tiles; the
county assignment step drops those.

Data: Speedtest by Ookla Global Fixed and Mobile Network Performance Maps, CC BY-NC-SA 4.0.
"""
import duckdb

from smm.download import fetch_once
from smm.paths import PROCESSED, RAW_OOKLA, config

URL = (
    "https://ookla-open-data.s3.us-west-2.amazonaws.com/parquet/performance/type=fixed/"
    "year={year}/quarter={quarter}/{year}-{month:02d}-01_performance_fixed_tiles.parquet"
)
COLUMNS = ["quadkey", "tile_x", "tile_y", "avg_d_kbps", "avg_u_kbps", "avg_lat_ms", "tests", "devices"]


def url_for(year: int, quarter: int) -> str:
    return URL.format(year=year, quarter=quarter, month=3 * (quarter - 1) + 1)


def bbox_filter(boxes: dict) -> str:
    """SQL predicate on tile centroids (tile_x = longitude, tile_y = latitude)."""
    parts = [
        f"(tile_x BETWEEN {b[0]} AND {b[2]} AND tile_y BETWEEN {b[1]} AND {b[3]})" for b in boxes.values()
    ]
    return " OR ".join(parts)


def filter_us(con: duckdb.DuckDBPyConnection, src, out, boxes: dict) -> tuple[int, int]:
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{src}')").fetchall()}
    missing = [c for c in COLUMNS if c not in cols]
    if missing:
        raise SystemExit(f"{src} lacks columns {missing}. Found: {sorted(cols)}")
    con.execute(
        f"""
        COPY (
            SELECT {", ".join(COLUMNS)} FROM read_parquet('{src}')
            WHERE ({bbox_filter(boxes)}) AND tests > 0
        ) TO '{out}' (FORMAT parquet)
        """
    )
    return con.execute(f"SELECT count(*), sum(tests) FROM read_parquet('{out}')").fetchall()[0]


def main() -> None:
    cfg = config()["ookla"]
    year, quarter = cfg["year"], cfg["quarter"]
    raw = fetch_once(url_for(year, quarter), RAW_OOKLA / f"fixed_{year}q{quarter}.parquet")
    PROCESSED.mkdir(parents=True, exist_ok=True)
    out = PROCESSED / "ookla_tiles_us.parquet"
    n, tests = filter_us(duckdb.connect(), raw, out, cfg["us_boxes"])
    print(f"Wrote {n:,} tiles ({tests:,} tests) for {year} Q{quarter} to {out}")


if __name__ == "__main__":
    main()
