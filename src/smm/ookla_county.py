"""Assign Ookla tiles to counties and summarise speeds per county.

Each ~610 m tile goes to the county that contains its centre point, using the Census
cartographic county boundaries. The 2021 file is used on purpose: it is the last one with
Connecticut's 8 old counties, which the FCC files and the ACS rollup use.

Writes:
- data/processed/ookla_tile_county.parquet  (quadkey -> county_fips)
- data/processed/ookla_county.parquet       (one row per county with tiles)
"""
import zipfile

import duckdb
import numpy as np
import shapefile
import shapely
from shapely.geometry import shape

from smm.download import fetch_once
from smm.paths import PROCESSED, RAW_GEO, config


def read_counties(zip_path) -> tuple[list[str], list[str], np.ndarray]:
    """GEOIDs, names and shapely polygons from a Census county shapefile zip."""
    with zipfile.ZipFile(zip_path) as zf:
        shp = [n for n in zf.namelist() if n.endswith(".shp")]
    if len(shp) != 1:
        raise SystemExit(f"Expected one .shp in {zip_path}, found {shp}")
    with shapefile.Reader(str(zip_path)) as r:
        fields = [f[0] for f in r.fields[1:]]
        gi, ni = fields.index("GEOID"), fields.index("NAME")
        geoids, names, geoms = [], [], []
        for sr in r.iterShapeRecords():
            geoids.append(sr.record[gi])
            names.append(sr.record[ni])
            geoms.append(shape(sr.shape.__geo_interface__))
    return geoids, names, np.array(geoms, dtype=object)


def assign(tile_x: np.ndarray, tile_y: np.ndarray, geoids: list[str], geoms: np.ndarray) -> np.ndarray:
    """County GEOID for each point, or None where no county contains it.

    A point exactly on a shared border matches two counties; it goes to the first one, so each
    tile is counted once.
    """
    points = shapely.points(tile_x, tile_y)
    tree = shapely.STRtree(geoms)
    pt_idx, poly_idx = tree.query(points, predicate="intersects")
    out = np.full(len(points), None, dtype=object)
    first = np.unique(pt_idx, return_index=True)[1]
    out[pt_idx[first]] = np.asarray(geoids, dtype=object)[poly_idx[first]]
    return out


SUMMARY_SQL = """
SELECT
    m.county_fips,
    count(*)                                                    AS ookla_tiles,
    sum(t.tests)                                                AS ookla_tests,
    sum(t.devices)                                              AS ookla_devices,
    median(t.avg_d_kbps) / 1000.0                               AS median_tile_down_mbps,
    sum(t.avg_d_kbps * t.tests) / sum(t.tests) / 1000.0         AS tests_weighted_down_mbps,
    median(t.avg_u_kbps) / 1000.0                               AS median_tile_up_mbps,
    median(t.avg_lat_ms)                                        AS median_tile_latency_ms,
    -- share of tests taken in tiles that average under the FCC 100/20 benchmark
    coalesce(sum(t.tests) FILTER (WHERE t.avg_d_kbps < 100000 OR t.avg_u_kbps < 20000), 0)
        / sum(t.tests)                                          AS share_tests_below_100_20
FROM tiles t
JOIN tile_county m USING (quadkey)
GROUP BY 1
"""


def assign_tiles(con: duckdb.DuckDBPyConnection, tiles_path, geoids: list[str], geoms: np.ndarray) -> dict:
    """Create views `tiles` and `tile_county` (only tiles inside a county). Returns match counts."""
    con.execute(f"CREATE OR REPLACE VIEW tiles AS SELECT * FROM read_parquet('{tiles_path}')")
    pts = con.execute("SELECT quadkey, tile_x, tile_y, tests FROM tiles").fetchnumpy()
    fips = assign(np.asarray(pts["tile_x"]), np.asarray(pts["tile_y"]), geoids, geoms)
    hit = np.array([f is not None for f in fips], dtype=bool)
    con.register("tile_county", {
        "quadkey": np.asarray(pts["quadkey"], dtype=object)[hit],
        "county_fips": fips[hit],
    })
    tests = np.asarray(pts["tests"])
    return {
        "tiles": len(fips), "tiles_in_county": int(hit.sum()),
        "tests": int(tests.sum()), "tests_in_county": int(tests[hit].sum()),
        "counties_without_tiles": sorted(set(geoids) - set(fips[hit])),
    }


def main() -> None:
    cfg = config()["geo"]
    url = cfg["county_shapes_url"]
    zip_path = fetch_once(url, RAW_GEO / url.rsplit("/", 1)[-1])
    geoids, _, geoms = read_counties(zip_path)
    print(f"Read {len(geoids)} county shapes")
    if "09001" not in geoids:
        raise SystemExit("County shapes lack Connecticut's old counties (09001); use the 2021 file")

    con = duckdb.connect()
    s = assign_tiles(con, PROCESSED / "ookla_tiles_us.parquet", geoids, geoms)
    print(
        f"Tiles in a county: {s['tiles_in_county']:,} of {s['tiles']:,} in the US boxes "
        f"({s['tests_in_county']:,} of {s['tests']:,} tests). The rest are in Canada, Mexico or offshore."
    )
    con.execute(f"COPY (SELECT * FROM tile_county) TO '{PROCESSED / 'ookla_tile_county.parquet'}' (FORMAT parquet)")
    out = PROCESSED / "ookla_county.parquet"
    con.sql(SUMMARY_SQL).write_parquet(str(out))
    n = con.execute(f"SELECT count(*) FROM read_parquet('{out}')").fetchall()[0][0]
    missing = s["counties_without_tiles"]
    print(f"Wrote {n} counties to {out}; {len(missing)} county shapes have no tiles: {missing[:15]}")


if __name__ == "__main__":
    main()
