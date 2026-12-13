"""Generate the record-bundle JSON Schema from the SQLite DDL (single source of truth).

The DDL (ddl/schema.sql) is authoritative. This module introspects it with
sqlite3 and writes jsonschema/record_bundle.schema.json so the interchange
format can never drift from the database. tests/test_all.py regenerates it and
fails if the committed file differs.
"""
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DDL = ROOT / "ddl" / "schema.sql"
OUT = ROOT / "jsonschema" / "record_bundle.schema.json"

# tables a bundle may carry, in load order (parents before children)
BUNDLE_TABLES = [
    "source", "source_citation", "person", "organization", "campaign", "method",
    "site", "sampling_feature", "interval", "sample", "alternate_identifier",
    "identity_assertion", "occurrence", "position", "aggregate", "aggregate_member",
    "measurement", "assemblage", "taxon_count", "series", "series_point",
    "external_record", "age_assignment", "qc_issue", "agent_role",
]
SKIP_COLS = {"fid", "geom"}   # computed by the loader

_TYPES = {"TEXT": "string", "REAL": "number", "INTEGER": "integer"}


def _enums_and_ranges(create_sql):
    enums, ranges = {}, {}
    flat = re.sub(r"--[^\n]*", "", create_sql)
    for col, body in re.findall(r"\(?\s*(\w+)\s+IN\s*\(([^()]*)\)", flat, flags=re.S):
        vals = re.findall(r"'([^']*)'", body)
        nums = re.findall(r"(?<!')\b(\d+)\b(?!')", body) if not vals else []
        if vals:
            enums[col] = vals
        elif nums:
            enums[col] = [int(n) for n in nums]
    for col, lo, hi in re.findall(r"(\w+)\s+BETWEEN\s+(-?\d+)\s+AND\s+(-?\d+)", flat):
        ranges[col] = (float(lo), float(hi))
    for col in re.findall(r"(\w+)\s*>=\s*0\b", flat):
        ranges.setdefault(col, (0.0, None))
    return enums, ranges


def build():
    con = sqlite3.connect(":memory:")
    con.executescript(DDL.read_text(encoding="utf-8"))
    defs = {}
    for t in BUNDLE_TABLES:
        sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
        enums, ranges = _enums_and_ranges(sql)
        props, required = {}, []
        for cid, name, ctype, notnull, dflt, pk in con.execute(f"PRAGMA table_info({t})"):
            if name in SKIP_COLS:
                continue
            jt = _TYPES.get(ctype.upper(), "string")
            p = {"type": jt if (notnull or pk) else [jt, "null"]}
            if name in enums:
                p["enum"] = enums[name] + ([] if (notnull or pk) else [None])
            if name in ranges:
                lo, hi = ranges[name]
                if lo is not None:
                    p["minimum"] = lo
                if hi is not None:
                    p["maximum"] = hi
            props[name] = p
            if (notnull or pk) and dflt is None:
                required.append(name)
        defs[t] = {"type": "object", "additionalProperties": False,
                   "properties": props, "required": required}
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://example.invalid/psdb/record_bundle.schema.json",
        "title": "PSDB record bundle",
        "description": ("Interchange format for harvesters (agents 3 and 4) and hand-built records. "
                        "Generated from ddl/schema.sql by gidb/jsonschema_gen.py - do not edit by hand."),
        "type": "object",
        "additionalProperties": False,
        "required": ["bundle_id", "description"],
        "properties": {
            "bundle_id": {"type": "string"},
            "description": {"type": "string"},
            "shape": {"type": "string"},
            "curation_notes": {"type": "array", "items": {"type": "string"}},
            **{t: {"type": "array", "items": {"$ref": f"#/$defs/{t}"}} for t in BUNDLE_TABLES},
        },
        "$defs": defs,
    }
    return schema


def write():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return OUT


if __name__ == "__main__":
    print(write())
