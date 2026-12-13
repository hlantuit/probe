"""End-to-end proof: examples build, validate, load into a GeoPackage, re-read their own sources,
and export. Plain asserts; run with:  .venv/Scripts/python tests/test_all.py
"""
import copy
import csv
import io
import json
import re
import sqlite3
import struct
import subprocess
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gidb import exports, jsonschema_gen, loader, validator  # noqa: E402

PY = sys.executable
OUT = ROOT / "out"
DB = OUT / "test_psdb.gpkg"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def bundles():
    files = [ROOT / "examples" / "00_context.json"] + sorted((ROOT / "examples").glob("E*.json"))
    return [(f, json.loads(f.read_text(encoding="utf-8"))) for f in files]


def t_schema_in_sync():
    committed = (ROOT / "jsonschema" / "record_bundle.schema.json").read_text(encoding="utf-8")
    fresh = json.dumps(jsonschema_gen.build(), indent=1, ensure_ascii=False) + "\n"
    check("json_schema_generated_from_ddl_is_current", committed == fresh)


def t_build_examples():
    r = subprocess.run([PY, "build_examples.py"], cwd=ROOT / "examples", capture_output=True, text=True,
                       encoding="utf-8", env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    check("examples_build", r.returncode == 0, r.stderr[-300:] if r.returncode else r.stdout.strip()[-120:])


def t_load_and_validate():
    OUT.mkdir(exist_ok=True)
    con = loader.create_db(DB)
    per = {}
    for f, b in bundles():
        iss = loader.load_bundle(con, b)
        per[b["bundle_id"]] = iss
        check(f"load_{b['bundle_id']}_no_errors", not [i for i in iss if i["severity"] == "error"])
    loader.finalize(con)
    con.commit()
    shapes = {b.get("shape") for _, b in bundles()}
    check("nine_shapes_covered", len(shapes - {"context"}) == 9, ", ".join(sorted(shapes - {"context"})))
    e8 = per["E8_aggregate_vs_members_mkh00"]
    swap = [i for i in e8 if i["rule"] == "dexcess_consistency" and "swapping" in i["message"]]
    check("swapped_d18O_dD_columns_detected_18_of_18", len(swap) == 18, f"{len(swap)}")
    rep3 = [i for i in per["E3_transect_mkh3"] if i["rule"] == "aggregate_reproduction"]
    check("meyer2002_upper_transect_reproduced_from_904088", rep3 and all(i["severity"] == "info" for i in rep3),
          f"{len(rep3)} statistics")
    rep8 = [i for i in e8 if i["rule"] == "aggregate_reproduction"]
    check("meyer2002_mkh00_reproduced_from_884614", rep8 and all(i["severity"] == "info" for i in rep8),
          f"{len(rep8)} statistics")
    conf = [i for i in per["E5_massive_ice_herschel"] if i["rule"] == "identity_location_conflict"]
    check("tsd_coordinate_conflict_flagged", len(conf) == 1, conf[0]["message"] if conf else "")
    fc = [i for i in per["E4_vertical_duvanny_yar"] if i["rule"] == "frame_consistency"]
    check("duvanny_yar_depth_plus_elevation_equals_55m", not fc)
    return con


def t_values_match_sources(con):
    """Independent re-read: every measurement whose occurrence points at a PANGAEA row is compared
    with the cell in the downloaded file."""
    con.row_factory = sqlite3.Row
    cache, checked, bad = {}, 0, []
    q = """SELECT m.measurement_id, m.value_as_given, m.source_locator AS mloc, o.source_locator AS oloc, s.local_copy
           FROM measurement m JOIN occurrence o ON o.occurrence_id = m.occurrence_id
           JOIN source s ON s.source_id = m.source_id WHERE s.local_copy LIKE '%PANGAEA_%.tab'"""
    for r in con.execute(q):
        mc = re.match(r'column "(.+)"$', r["mloc"])
        mo = re.match(r"rows? ([^=]+)=(.+)$", r["oloc"] or "")
        if not mc or not mo:
            continue
        path = ROOT.parent / r["local_copy"]
        if path not in cache:
            head, body = path.read_text(encoding="utf-8").split("*/\n", 1)
            rows = list(csv.reader(io.StringIO(body), delimiter="\t"))
            cache[path] = [dict(zip(rows[0], x)) for x in rows[1:]]
        key, val = mo.group(1).strip(), mo.group(2).strip().split(" (")[0].strip("'")
        hit = [x for x in cache[path] if any(k.startswith(key) and x[k] == val for k in x)]
        if not hit:
            continue
        checked += 1
        if hit[0].get(mc.group(1), "").strip() != r["value_as_given"]:
            bad.append((r["measurement_id"], mc.group(1), hit[0].get(mc.group(1)), r["value_as_given"]))
    check("measurements_equal_source_cells", checked > 500 and not bad, f"{checked} cells re-read, {len(bad)} mismatches {bad[:2]}")


def t_geopackage():
    import pyogrio
    warnings.simplefilter("ignore")
    layers = dict(pyogrio.list_layers(DB))
    check("gpkg_layers_are_points", layers.get("site") == "Point" and layers.get("sampling_feature") == "Point")
    info = pyogrio.read_info(DB, layer="site")
    con = sqlite3.connect(DB)
    n = con.execute("SELECT count(*) FROM site").fetchone()[0]
    check("gpkg_site_feature_count", info["features"] == n, f"{info['features']} features")
    meta, fids, geoms, fields = pyogrio.raw.read(DB, layer="site", return_fids=True)
    names = list(meta["fields"])
    ok = 0
    for g, lat, lon in zip(geoms, fields[names.index("lat")], fields[names.index("lon")]):
        x, y = struct.unpack("<dd", bytes(g)[5:21])
        ok += abs(x - lon) < 1e-9 and abs(y - lat) < 1e-9
    check("gpkg_geometry_equals_lat_lon_columns", ok == n, f"{ok}/{n}")


def t_negative():
    """The validator must reject broken encodings."""
    by = {b["bundle_id"]: b for _, b in bundles()}
    ctx = by["00_context"]
    known = {"source": {s["source_id"] for s in ctx["source"]}, "site": {s["site_id"] for s in ctx["site"]},
             "method": {m["method_id"] for m in ctx["method"]}, "organization": {o["org_id"] for o in ctx["organization"]},
             "person": {p["person_id"] for p in ctx["person"]}, "campaign": {c["campaign_id"] for c in ctx["campaign"]}}

    def rules(b):
        return {i["rule"] for i in validator.validate_bundle(b, known) if i["severity"] == "error"}
    base = by["E6_engineering_log_ec01"]
    b = copy.deepcopy(base)
    p = next(x for x in b["position"] if x.get("top") is not None and x.get("bottom") is not None)
    p["top"], p["bottom"] = p["bottom"] + 1, p["top"]
    check("reject_depth_top_below_bottom", "position_order" in rules(b))
    b = copy.deepcopy(by["E1_grab_kay_point"])
    m = next(x for x in b["measurement"] if x["censoring"] == "lt")
    m["censoring"], m["value_num"] = "none", 0.1
    check("reject_lt_string_without_censoring", "censoring_consistency" in rules(b))
    b = copy.deepcopy(base)
    b["sample"][0]["sf_id"] = "sf:does_not_exist"
    check("reject_dangling_reference", "dangling_ref" in rules(b))
    b = copy.deepcopy(base)
    b["sample"].append(copy.deepcopy(b["sample"][0]))
    check("reject_duplicate_id", "duplicate_id" in rules(b))
    b = copy.deepcopy(ctx)
    del b["site"][0]["location_uncertainty_m"]
    check("reject_site_without_location_uncertainty", "schema" in {i["rule"] for i in validator.validate_bundle(b) if i["severity"] == "error"})
    b = copy.deepcopy(by["E2_core_bk8_multiproxy"])
    s = next(x for x in b["sample"] if x["sample_kind"] == "core_section")
    p = next(x for x in b["position"] if x.get("sample_id") == s["sample_id"])
    p["top"], p["bottom"] = p["top"] + 5, p["bottom"] + 5
    check("reject_sample_outside_its_interval", "interval_membership" in rules(b))


def t_queries(con):
    con.row_factory = sqlite3.Row
    multi = con.execute("SELECT count(*) FROM v_sample_sources WHERE n_sources >= 2").fetchone()[0]
    check("cross_dataset_samples_mkh3", multi == 35, f"{multi} samples carried by >=2 datasets")
    fam = con.execute("SELECT family, n_sources FROM v_feature_families WHERE sf_label='BK-8'").fetchall()
    fams = {r["family"] for r in fam}
    n_src = con.execute("""SELECT count(DISTINCT source_id) FROM (
        SELECT source_id FROM measurement m JOIN sample s ON s.sample_id=m.sample_id WHERE s.sf_id='sf:bk8'
        UNION SELECT source_id FROM assemblage a JOIN sample s ON s.sample_id=a.sample_id WHERE s.sf_id='sf:bk8'
        UNION SELECT source_id FROM series r JOIN sample s ON s.sample_id=r.sample_id WHERE s.sf_id='sf:bk8')""").fetchone()[0]
    asm = {r[0] for r in con.execute("SELECT assemblage_kind FROM assemblage a JOIN sample s ON s.sample_id=a.sample_id WHERE s.sf_id='sf:bk8'")}
    check("bk8_multiproxy_join", len(fams) >= 4 and n_src >= 6 and {"pollen_spores", "dna_metabarcoding"} <= asm,
          f"families {sorted(fams)}; {n_src} sources incl. assemblages {sorted(asm)}")
    dup = con.execute("SELECT count(*) FROM identity_assertion WHERE relation='same_result_as'").fetchone()[0]
    check("gfz_values_linked_not_double_counted", dup == 40, f"{dup} same_result_as links (20 GFZ samples x TOC, d13C)")
    noseq = con.execute("SELECT count(*) FROM taxon_count WHERE taxon_as_given GLOB '*[acgt][acgt][acgt][acgt][acgt][acgt][acgt][acgt][acgt][acgt]*'").fetchone()[0]
    check("no_dna_sequences_stored", noseq == 0)


def t_exports():
    out = OUT / "test_exports"
    out.mkdir(parents=True, exist_ok=True)
    files = exports.pangaea_flat(DB, out)
    kp = (out / "pangaea_flat" / "KP12-IW1.tab").read_text(encoding="utf-8")
    check("pangaea_flat_written", len(files) >= 9 and "<0.10" in kp, f"{len(files)} files")
    n = exports.inice(DB, out / "inice.csv")
    rows = list(csv.DictReader(open(out / "inice.csv", encoding="utf-8")))
    wet = [r for r in rows if r["ice_content_variable"] == "gravimetric_water_content_wet_basis"]
    ok = all(abs(float(r["value"]) - 100 * float(d["value"]) / (100 + float(d["value"]))) < 0.01
             for r in wet for d in rows if d["record_id"] + ":wet" == r["record_id"])
    check("inice_written_with_flagged_derivations", n > 0 and wet and ok and all(r["is_derived"] == "1" for r in wet),
          f"{n} rows, {len(wet)} derived wet-basis")
    nrow, nmiss = exports.igsn_batch(DB, out)
    check("igsn_batch_written", nrow > 0, f"{nrow} rows; {nmiss} still miss a mandatory field (affiliation is not in our data)")
    nl, skipped = exports.carbon_layers(DB, out)
    lay = list(csv.DictReader(open(out / "carbon_iscn3_layer.csv", encoding="utf-8")))
    r35 = [r for r in lay if r["layer_top (cm)"] == "35.0" and r["profile_name"] == "BK-8"]
    check("iscn_uses_original_not_rereported_toc", r35 and r35[0]["oc (percent)"] == "3.5", r35[0]["oc (percent)"] if r35 else "")
    nh = exports.permhg_soil(DB, out / "permhg.csv")
    # RHgC formula checked against PermHg's own published rows
    src = next((ROOT / "sources" / "standards" / "compilations").rglob("soil_hg.csv"))
    tot = agree = 0
    for r in csv.DictReader(open(src, encoding="utf-8-sig")):
        try:
            hg, soc, rh = float(r["STHg"]), float(r["SOC"]), float(r["RHgC"])
        except ValueError:
            continue
        if -999 in (hg, soc, rh) or soc <= 0:
            continue
        tot += 1
        agree += abs(hg / (soc * 10) - rh) <= 0.01 * abs(rh) + 1e-6
    # 2026-10-02: 2303/2482 rows agree; the rest sit in 5 of 29 papers (Tarbier_2021, Zolkos_2024,
    # Fahnestock_2019, Halbach_2017, Obrist_2017) whose RHgC appears to be carried as reported
    check("permhg_rhgc_formula_matches_their_data", nh > 0 and tot > 0 and agree / tot > 0.9,
          f"{agree}/{tot} PermHg rows satisfy RHgC = STHg/(SOC*10)")
    pkg = exports.datapackage(DB, out)
    from frictionless import validate
    rep = validate(str(pkg))
    check("frictionless_datapackage_valid", rep.valid, f"{len(rep.tasks)} resources")


if __name__ == "__main__":
    t_schema_in_sync()
    t_build_examples()
    con = t_load_and_validate()
    t_values_match_sources(con)
    con.close()
    t_geopackage()
    t_negative()
    con = sqlite3.connect(DB)
    t_queries(con)
    con.close()
    t_exports()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed")
    sys.exit(1 if bad else 0)
