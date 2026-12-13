"""Minimal GeoPackage 1.3 support with the standard library only.

We only need POINT geometries in EPSG:4326 for `site` and `sampling_feature`.
Writes the three mandatory metadata tables and registers feature/attribute
tables in gpkg_contents. Verified by opening the file with GDAL (pyogrio) in
tests/test_all.py.
"""
import struct

APPLICATION_ID = 0x47504B47  # 'GPKG'
USER_VERSION = 10300         # GeoPackage 1.3.0

_SRS_SQL = [
    """CREATE TABLE IF NOT EXISTS gpkg_spatial_ref_sys (
        srs_name TEXT NOT NULL, srs_id INTEGER NOT NULL PRIMARY KEY,
        organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL,
        definition TEXT NOT NULL, description TEXT)""",
    """CREATE TABLE IF NOT EXISTS gpkg_contents (
        table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL,
        identifier TEXT UNIQUE, description TEXT DEFAULT '',
        last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
        srs_id INTEGER, CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id))""",
    """CREATE TABLE IF NOT EXISTS gpkg_geometry_columns (
        table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL,
        srs_id INTEGER NOT NULL, z TINYINT NOT NULL, m TINYINT NOT NULL,
        CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name),
        CONSTRAINT fk_gc_tn FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
        CONSTRAINT fk_gc_srs FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys (srs_id))""",
]

_WGS84_WKT = ('GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,'
              'AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0,'
              'AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],'
              'AXIS["Latitude",NORTH],AXIS["Longitude",EAST],AUTHORITY["EPSG","4326"]]')


def init(con):
    con.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    con.execute(f"PRAGMA user_version = {USER_VERSION}")
    for sql in _SRS_SQL:
        con.execute(sql)
    rows = [
        ("Undefined cartesian SRS", -1, "NONE", -1, "undefined", "undefined cartesian coordinate reference system"),
        ("Undefined geographic SRS", 0, "NONE", 0, "undefined", "undefined geographic coordinate reference system"),
        ("WGS 84 geodetic", 4326, "EPSG", 4326, _WGS84_WKT, "longitude/latitude coordinates in decimal degrees on the WGS 84 spheroid"),
    ]
    con.executemany("INSERT OR IGNORE INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)", rows)


def point_blob(lon, lat, srs_id=4326):
    """GeoPackage binary: 'GP', version 0, flags (little endian, no envelope), srs_id, WKB point."""
    header = b"GP" + bytes([0, 0b00000001]) + struct.pack("<i", srs_id)
    wkb = struct.pack("<BIdd", 1, 1, float(lon), float(lat))
    return header + wkb


def register_feature_table(con, table, geom_col="geom", description=""):
    ext = con.execute(f"SELECT min(lon), min(lat), max(lon), max(lat) FROM {table} WHERE lon IS NOT NULL").fetchone()
    con.execute("INSERT OR REPLACE INTO gpkg_contents (table_name, data_type, identifier, description, "
                "min_x, min_y, max_x, max_y, srs_id) VALUES (?,?,?,?,?,?,?,?,4326)",
                (table, "features", table, description, *ext))
    con.execute("INSERT OR REPLACE INTO gpkg_geometry_columns VALUES (?,?,?,?,0,0)",
                (table, geom_col, "POINT", 4326))


def register_attribute_table(con, table, description=""):
    con.execute("INSERT OR REPLACE INTO gpkg_contents (table_name, data_type, identifier, description) "
                "VALUES (?,?,?,?)", (table, "attributes", table, description))
