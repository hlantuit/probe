"""Write the schema-loader view of the vocabularies: vocab/slot_<slot>.csv with columns
    slot, code, label, definition, source_ref, canonical_unit, family
(schema/gidb/loader.py reads every nomenclature/vocab/*.csv that has 'slot' and 'code' columns).

Slots produced here from the nomenclature vocabularies:
  material_type, ice_type (= ice_form + ice_genesis codes, see REPORT), ice_form, ice_genesis, ice_timing, cryostructure,
  sediment_texture, stratigraphic_unit, cryostrat_layer, ice_content_quantity
Slots taken from vocab/measurement/loader/ (measurement helper), copied verbatim if present:
  variable, method, sampling_device, sampling_feature_type, location_accuracy, licence, permafrost_zone
Also writes crosswalks/xw_schema_provisional_to_nomenclature.csv (provisional schema codes -> our codes).
"""
import csv
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VOC = os.path.join(ROOT, "vocab")
MEAS_LOADER = os.path.join(VOC, "measurement", "loader")
PROVISIONAL = os.path.join(os.path.dirname(ROOT), "schema", "vocab_provisional", "provisional_terms.csv")
HDR = ["slot", "code", "label", "definition", "source_ref", "canonical_unit", "family"]


def read(fn):
    with open(os.path.join(VOC, fn), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def src(r, key="source", loc="source_loc"):
    s = (r.get(key) or "").strip()
    l_ = (r.get(loc) or "").strip()
    return f"{s} ({l_})" if l_ else s


def write(slot, rows):
    path = os.path.join(VOC, f"slot_{slot}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HDR)
        w.writeheader()
        for r in rows:
            r = {k: r.get(k, "") for k in HDR}
            r["slot"] = slot
            w.writerow(r)
    return len(rows)


def main():
    counts = {}
    mat = [dict(code=r["code"], label=r["label"], definition=r["definition"], source_ref=src(r), family="material") for r in read("material_type.csv")]
    counts["material_type"] = write("material_type", mat)
    gen = [dict(code=r["code"], label=r["label"], definition=r["definition"], source_ref=src(r), family="ice_genesis") for r in read("ground_ice_genetic.csv")]
    form = [dict(code=r["code"], label=r["label"], definition=r["definition"] + (f" Threshold: {r['size_or_threshold']}" if r["size_or_threshold"] else ""),
                 source_ref=src(r), family="ice_form") for r in read("ground_ice_form.csv")]
    tim = [dict(code=r["code"], label=r["label"], definition=r["definition"], source_ref=src(r), family="ice_timing") for r in read("ice_timing.csv")]
    counts["ice_genesis"] = write("ice_genesis", gen)
    counts["ice_form"] = write("ice_form", form)
    counts["ice_timing"] = write("ice_timing", tim)
    counts["ice_type"] = write("ice_type", form + gen)
    cs = [dict(code=r["code"], label=r["label"] + (f" [{r['published_code']}]" if r["published_code"] else ""),
               definition=r["definition"] + (f" Visible ice: {r['visible_ice']}." if r["visible_ice"] else "") + (f" Size: {r['size_rule']}." if r["size_rule"] else ""),
               source_ref=src(r), family=r["category"]) for r in read("cryostructure.csv")]
    counts["cryostructure"] = write("cryostructure", cs)
    hs = [dict(code=r["code"], label=r["label"], definition=r["rule"], source_ref=src(r), family=r["kind"]) for r in read("host_sediment.csv")
          if r["kind"] in ("texture_class", "texture_subclass", "organic_material", "lithology_family", "particle_size_fraction")]
    counts["sediment_texture"] = write("sediment_texture", hs)
    ctx = read("cryostrat_context.csv")
    counts["stratigraphic_unit"] = write("stratigraphic_unit", [dict(code=r["code"], label=r["label"], definition=r["definition"], source_ref=src(r), family=r["group"])
                                                                for r in ctx if r["group"] in ("strat_unit", "permafrost_genesis", "unit_type")])
    counts["cryostrat_layer"] = write("cryostrat_layer", [dict(code=r["code"], label=r["label"], definition=r["definition"] + (f" Field codes: {r['field_codes']}." if r["field_codes"] else ""),
                                                               source_ref=src(r), family=r["group"]) for r in ctx if r["group"] in ("layer", "popov_horizon", "discontinuity", "feature")])
    icq = read("ice_content_quantities.csv")
    counts["ice_content_quantity"] = write("ice_content_quantity", [dict(code=r["code"], label=r["label"], definition=r["definition"] + f" Basis: {r['basis']}. Formula: {r['formula']}",
                                                                         source_ref=r["source"], canonical_unit="dimensionless", family="cryostratigraphy") for r in icq])
    # helper-produced slots
    if os.path.isdir(MEAS_LOADER):
        for fn in sorted(os.listdir(MEAS_LOADER)):
            if fn.endswith(".csv"):
                with open(os.path.join(MEAS_LOADER, fn), encoding="utf-8-sig") as f:
                    rd = csv.DictReader(f)
                    if not rd.fieldnames or not {"slot", "code"} <= set(rd.fieldnames):
                        continue
                    rows = list(rd)
                slots = {r["slot"] for r in rows}
                for sl in slots:
                    counts[sl] = write(sl, [r for r in rows if r["slot"] == sl])
    # provisional -> nomenclature mapping (for agent 2 / harvesters)
    PROV_MAP = {
        ("material_type", "ice"): ("MAT_ICE", "exact"), ("material_type", "meltwater"): ("MAT_WATER_MELT", "exact"),
        ("material_type", "pore_water"): ("MAT_WATER_PORE", "exact"), ("material_type", "bulk_frozen_sediment"): ("MAT_CORE", "exact"),
        ("material_type", "sediment"): ("MAT_SED", "exact"), ("material_type", "peat"): ("MAT_ORG", "exact"),
        ("material_type", "plant_macrofossil"): ("MAT_REMAINS", "narrower"), ("material_type", "surface_water"): ("MAT_WATER_REF", "narrower"),
        ("ice_type", "ice_wedge"): ("GEN_WEDGE", "exact"), ("ice_type", "massive_ice"): ("FORM_MASSIVE", "exact"),
        ("ice_type", "buried_glacier_ice"): ("GEN_BUR_GLAC", "exact"), ("ice_type", "buried_lake_ice"): ("GEN_BUR_LAKE", "exact"),
        ("ice_type", "segregated_ice"): ("GEN_SEG", "lossy"), ("ice_type", "intrasedimental_ice"): ("GEN_SEGINTR", "exact"),
    }
    out = os.path.join(ROOT, "crosswalks", "xw_schema_provisional_to_nomenclature.csv")
    with open(PROVISIONAL, encoding="utf-8") as f, open(out, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g)
        w.writerow(["slot_name", "provisional_code", "provisional_label", "nomenclature_code", "relation", "note"])
        for r in csv.DictReader(f):
            key = (r["slot"], r["code"])
            if key in PROV_MAP:
                code, rel = PROV_MAP[key]
                note = ""
                if key == ("ice_type", "segregated_ice"):
                    note = "provisional label 'segregated / intrasedimental ice' merges two genetic classes: GEN_SEG and GEN_SEGINTR"
                if key == ("material_type", "plant_macrofossil"):
                    note = "MAT_REMAINS also covers wood, bone, insects"
                w.writerow([r["slot"], r["code"], r["label"], code, rel, note])
            elif r["slot"] in ("material_type", "ice_type"):
                w.writerow([r["slot"], r["code"], r["label"], "", "no-equivalent", "not mapped"])
            else:
                w.writerow([r["slot"], r["code"], r["label"], "", "", "see vocab/measurement/ (helper) mapping for this slot"])
    for k, v in counts.items():
        print(f"slot_{k}.csv {v}")


if __name__ == "__main__":
    main()
