"""Offline tests of the round-5 repairs of the literature table loader (DocBuilderR5 in hpc/extract_tables.py, extract_mapping_overrides.json) for the
faults of audit round 5. Every fixture is a few rows of the round-5 packet's
table (the cells as stored); the model's mapping is re-created as the stored mapping record has it, and a person's override is set for the test
document where the repair is an override field. Each table goes through collect_mappings and build_table of the round-5 builder; where the fault is
the round-4 builder's, it is run too and shown to have it. No database, no network.

    python -B hpc/tests/test_round5_literature.py          (PASS / FAIL per check, exit code 1 on any failure)
The quotes of the round-5 overrides are checked against the stored page texts when $DATA/extract_tables is there (Albedo), else skipped."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hpc"))
sys.path.insert(0, str(ROOT / "schema"))
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables as X                 # noqa: E402
import extract_tables_llm as LL            # noqa: E402
import extract_tables_load as L            # noqa: E402

VOCAB = LL.load_vocab()
GAZ_POINT = {"lat": 69.0, "lon": -139.0, "lat_s": "69.0", "lon_s": "-139.0", "name": "test place", "accuracy": "place_name_only", "unc": 5000.0,
             "basis": "class_default_convention"}


# ---------------------------------------------------------------------------------------------------------------
# harness (as test_round4_literature.py, with the round-5 builder by default and per-test overrides)
# ---------------------------------------------------------------------------------------------------------------
def table(tid, page, cells, caption="", notes="", preamble=None, label="", continues=None):
    nr, nc = len(cells), max(len(r) for r in cells)
    cells = [list(r) + [""] * (nc - len(r)) for r in cells]
    return {"table_id": tid, "page": page, "index": int(tid.split("t")[-1]), "cells": cells, "caption": caption, "notes": notes, "label": label,
            "preamble": preamble or [], "merged": False, "kind": "pdf", "continues": continues,
            "stats": {"n_rows": nr, "n_cols": nc, "n_nonempty": sum(1 for r in cells for c in r if c)}}


def col(c, header, variable, unit=None, **kw):
    return dict({"col": c, "header": header, "variable": variable, "unit": unit}, **kw)


def mapping(header_rows, columns, id_col=None, feature_col=None, depth=None, material=None, feature_kind="core", ttype="sample_data", **kw):
    return dict({"table_type": ttype, "reason": "test", "header_rows": header_rows, "id_col": id_col, "feature_col": feature_col, "fill_down_cols": [],
                 "depth": depth or {}, "columns": columns, "material": material, "feature_kind": feature_kind, "site": {}}, **kw)


class Doc:
    """One document through collect_mappings and build_table. tables: [(table, mapping or None, verify or None)]; overrides {table_id: fields}."""

    def __init__(self, doc_id, tables, pages=None, builder=None, review=None, gazetteer=True, overrides=None):
        for tid, o in (overrides or {}).items():
            L.MAPPING_OVERRIDES[f"{doc_id}|{tid}"] = o
        self.ctx = L.Ctx()
        if gazetteer:
            self.ctx.gazetteer[(doc_id, "")] = GAZ_POINT
        if review:
            self.ctx.site_review = review
        tj = {"tables": [t for t, m, v in tables], "route": "pdf", "md5": None}
        recs = {LL.mapping_key(doc_id, t): {"mapping": m, "verify": v} for t, m, v in tables if m is not None}
        meta = {"doc_id": doc_id, "doi": "", "language": "en", "authors": "Test, A.", "year": "2020", "title": "test"}
        try:
            self.db = (builder or X.DocBuilderR5)(self.ctx, meta, tj, pages or [""] * 400, recs)
            self.db.collect_mappings(VOCAB)
            self.db.src = "src:test"
            self.bundles = []
            for t, m, v in tables:
                clean = self.db.accepted.get(t["table_id"])
                if not clean:
                    continue
                for tt, cl in self.db.table_parts(t, clean):
                    b, n = self.db.build_table(tt, cl, None)
                    if b is not None:
                        self.bundles.append(b)
        finally:
            for tid in overrides or {}:
                L.MAPPING_OVERRIDES.pop(f"{doc_id}|{tid}", None)

    def rows(self, kind):
        return [x for b in self.bundles for x in b.d.get(kind, [])]

    def labels(self):
        return [s["label"] for s in self.rows("sample")]

    def sample(self, label):
        hit = list({s["sample_id"]: s for s in self.rows("sample") if s["label"] == label}.values())    # one sample in two tables: one id
        assert len(hit) == 1, f"{len(hit)} samples labelled {label!r}: {self.labels()}"
        return hit[0]

    def positions(self, label):
        sid = self.sample(label)["sample_id"]
        return [p for p in self.rows("position") if p["sample_id"] == sid]

    def meas(self, label):
        sid = self.sample(label)["sample_id"]
        return {m["variable_code"]: m for m in self.rows("measurement") if m["sample_id"] == sid}

    def meas_list(self, label):
        sid = self.sample(label)["sample_id"]
        return [m for m in self.rows("measurement") if m["sample_id"] == sid]

    def site(self, label):
        sf = {f["sf_id"]: f for f in self.rows("sampling_feature")}
        st = {s["site_id"]: s for s in self.rows("site")}
        return st[sf[self.sample(label)["sf_id"]]["site_id"]]


def pages_with(quotes):
    pages = [""] * 400
    for pg, q in quotes:
        pages[pg - 1] += " " + q
    return pages


def yes(*cols):
    return {str(c): {"verdict": "yes", "why": "test"} for c in cols}


# ---------------------------------------------------------------------------------------------------------------
# BzPM reports: profile headings, ice abs. / grav.
# ---------------------------------------------------------------------------------------------------------------
BZPM_489 = [["No.", "sample", "Height m asl", "lithology", "colour", "cryostructures", "ice abs.", "ice grav.", "carb."],
            ["Mak-4, 73.6075°N, 117.1819°E; 15.08.2003"] * 9,
            ["42", "Mak-4-1", "11,7", "paleosol, cryoturbated", "brownish", "", "33,2", "49,8", "-"],
            ["43", "Mak-4-2", "12", "fine sand, single plant remains", "yellowish grey", "banded, diagonal ice lenses", "31,9", "46,8", "-"],
            ["Mak-5; 73.6075°N, 117.1824°E; 16.08.2003"] * 9,
            ["46", "Mak-5-1", "13,5", "fine-sand silt", "grey-brown", "banded, broken lens-like", "48,4", "93,9", "++"],
            ["48", "Mak-5-3", "14,3", "paleosol, peat inclusion", "brownish- grey", "", "70", "232,8", "++"]]


def bzpm_489_doc(builder=None):
    t = table("p185t1", 185, BZPM_489)
    m = mapping([1], [col(6, "cryostructures", "cryostructure"), col(7, "ice abs.", "ice_content_unspecified"), col(8, "ice grav.", "ice_content_gravimetric")],
                id_col=2, depth={"value_col": 3, "unit": "m", "axis": "elevation_asl"}, material="MAT_SED")
    return Doc("bzpm:r5test489", [(t, m, yes(6, 7, 8))], builder=builder)


def test_profile_heading_rows_are_not_samples():
    """BzPM 0489 p185 / 0550 p162 (R5 literature_538/602): the profile heading copied into every slot of its row was a sample whose
    cryostructure was the heading text."""
    r4 = bzpm_489_doc(X.DocBuilderR4)
    assert "Mak-4-1" not in r4.labels(), r4.labels()             # the fault: a row of decimal-comma values only was dropped as 'no value'
    d = bzpm_489_doc()
    assert sorted(d.labels()) == ["Mak-4-1", "Mak-4-2", "Mak-5-1", "Mak-5-3"], d.labels()
    assert d.ctx.rows_skipped["spanning heading copied into every slot of its row: not a sample (round 5)"] == 2


def test_ice_abs_and_grav_basis_from_their_arithmetic():
    """BzPM 0489/0550/0636 (sweep S5_lit_ice_unspecified, 338 values): 'ice abs.' = 100 grav./(100 + grav.) on every row, so abs. is ice per wet
    mass and grav. ice per dry mass; decimal commas are read."""
    r4 = bzpm_489_doc(X.DocBuilderR4).meas("Mak-5-3")
    assert set(r4) == {"ice_content_unspecified"}, r4                                         # the fault: both unspecified
    me = bzpm_489_doc().meas("Mak-5-1")
    assert me["ice_content_gravimetric_wet"]["value_num"] == 48.4, me
    assert me["ice_content_gravimetric"]["value_num"] == 93.9 and "per dry mass" in me["ice_content_gravimetric"]["qc_note"], me
    assert bzpm_489_doc().meas("Mak-5-3")["ice_content_gravimetric"]["value_num"] == 232.8


def test_review_not_carried_over_a_profile_heading():
    """BzPM 0550 p168 (R5 literature_570): a row the coordinate review does not name took the entry of the row above, across a profile heading
    (Kha samples at Ebe-4, 66 km off)."""
    t = table("p168t1", 168, [["No", "sample", "height [m]", "ice abs.", "ice grav."],
                              ["Ebe-4: exposure below the camp site, 72,9653°N, 123,8071°E, 22.08.2005"] * 5,
                              ["29", "Ebe-4-16", "0.8", "21.0", "26.6"], ["30", "Ebe-4-17", "1.0", "20.0", "25.0"],
                              ["Kha-1: Khardang Island, lower sands, 72.9500 °N, 124.2080 °E, 26.08.2005"] * 5,
                              ["162", "Kha-1-2", "0.4", "16.7", "20.1"], ["163", "Kha-1-3", "0.8", "17.0", "20.5"],
                              ["164", "Kha-1-4", "1.0", "18.0", "22.0"]])
    m = mapping([1], [col(4, "ice abs.", "ice_content_unspecified"), col(5, "ice grav.", "ice_content_gravimetric")], id_col=2,
                depth={"value_col": 3, "unit": "m", "axis": "height_above_base"})
    rv = {"review_line": 42, "basis": "document_table", "proposed_lat": "72.9653", "proposed_lon": "123.8071", "proposed_unc_m": "10", "current_lat": "72.9653",
          "current_lon": "123.8071", "current_unc_m": "10", "site_name_as_stored": "Ebe Sise Island", "site_label_as_given": "Ebe-4", "split_needed": "no",
          "evidence": "'Ebe-4: exposure below the camp site'", "note": "", "page": "162"}
    review = {("src:test", "", 168, 1, 3): rv}
    r4 = Doc("bzpm:r5testrev", [(t, m, yes(4, 5))], builder=X.DocBuilderR4, review=review)
    assert abs(r4.site("Kha-1-2")["lat"] - 72.9653) < 1e-6                                       # the fault
    d = Doc("bzpm:r5testrev", [(t, m, yes(4, 5))], review=review)
    assert abs(d.site("Kha-1-2")["lat"] - 72.95) < 1e-6 and abs(d.site("Ebe-4-17")["lat"] - 72.9653) < 1e-6


def test_lithology_cell_decides_over_the_profile_heading():
    """BzPM 0550 p168 Kha-2-7/2-8 (R5 literature_521/549): lithology 'peat, moss' under 'Kha-2: ..., lower sand to Ice Complex' stayed MAT_SED."""
    t = table("p168t1", 168, [["No", "sample", "height [m]", "lithology", "ice abs.", "ice grav."],
                              ["Kha-2: Khardang Island, lower sand to Ice Complex, 72.9510 °N, 124.2220 °E, 27./30.08.2005"] * 6,
                              ["173", "Kha-2-7", "5", "peat, moss", "51.3", "105.3"], ["175", "Kha-2-9", "5.4", "fine sand", "20.1", "25.2"]])
    m = mapping([1], [col(5, "ice abs.", "ice_content_unspecified"), col(6, "ice grav.", "ice_content_gravimetric")], id_col=2,
                depth={"value_col": 3, "unit": "m", "axis": "height_above_base"}, material="MAT_SED")
    assert Doc("bzpm:r5testlith", [(t, m, yes(5, 6))], builder=X.DocBuilderR4).sample("Kha-2-7")["material_type_code"] == "MAT_SED"   # the fault
    d = Doc("bzpm:r5testlith", [(t, m, yes(5, 6))])
    assert d.sample("Kha-2-7")["material_type_code"] == "MAT_ORG" and d.sample("Kha-2-9")["material_type_code"] == "MAT_SED"


# ---------------------------------------------------------------------------------------------------------------
# '±' columns, ages of an age model
# ---------------------------------------------------------------------------------------------------------------
def test_two_pm_columns_14c_and_calibrated():
    """Strauss 2015 Table 4-1 (R5 literature_629/630/642): the second '±' (2-sigma of the calibrated age) was stored as a second 14C error and
    the first had no unit."""
    t = table("p74t1", 74, [["", "", "", "", "", "", "Calibrated", "", ""],
                            ["Lab. no.", "Sample", "Depth", "Height", "Age (a BP)", "±", "ages 2σ (a", "±", ""],
                            ["", "name", "(m b.s.l.)", "(m a.s.l.)", "", "", "BP)", "", ""],
                            ["Poz-42073", "Buo-01-A-04", "1.8", "7.6", "8140", "50", "9075", "78", ""],
                            ["Poz-42080", "Buo-03-A-03", "1.3", "28.7", "4760", "40", "5519", "70", ""]])
    m = mapping([1, 2, 3], [col(1, "Lab. no.", "lab_code"), col(5, "Age (a BP)", "radiocarbon_age", "a BP"), col(6, "±", "radiocarbon_age_error"),
                            col(7, "Calibrated ages 2σ (a BP)", "calibrated_age", "a BP"), col(8, "±", "radiocarbon_age_error")], id_col=2)
    r4 = Doc("lit:LIT-r5pm", [(t, m, yes(1, 5, 6, 7, 8))], builder=X.DocBuilderR4)
    assert sum(1 for x in r4.meas_list("Buo-01-A-04") if x["variable_code"] == "radiocarbon_age_error") == 2               # the fault
    d = Doc("lit:LIT-r5pm", [(t, m, yes(1, 5, 6, 7, 8))])
    ml = d.meas_list("Buo-01-A-04")
    errs = [x for x in ml if x["variable_code"] == "radiocarbon_age_error"]
    assert len(errs) == 1 and errs[0]["value_as_given"] == "50" and errs[0]["unit_as_given"] == "a", errs
    cal = next(x for x in ml if x["variable_code"] == "calibrated_age")
    assert cal["value_as_given"] == "9075" and cal["uncertainty"] == 78.0 and cal["uncertainty_kind"] == "2sigma", cal


MAHONY_A = [["Site", "Sample", "Cal yr BP", "Cal yr BP", "Cal yr BP", "14C date", "±", "Lab ID", "Low mass", "Material"],
            ["", "", "(mean)", "max (1σ)", "min (1σ)", "", "", "", "samples (mgC)", ""],
            ["Black Hills", "MM12-75", "27,220", "28,845", "25,725", "22,930", "810", "UCIAMS-131097", "0.052", "grass"],
            ["Black Hills", "MM12-67", "27,575", "27,750", "27,450", "23,360", "100", "UCIAMS-114718", "-", "arctic ground squirrel nest"]]
MAHONY_D = [["Site", "Unit", "Sample", "Material", "Height in section (m)", "Age of organics (cal yrs BP)", "Age of waters (cal yrs BP)", "δ2H (‰)"],
            ["Black Hills", "Unit 3", "MM12-75", "hand sample", "3.30", "27,220", "26,755", "-224.5"],
            ["Black Hills", "Unit 3", "MM12-74", "hand sample", "2.80", "25,890", "25,425", "-223.7"],
            ["Black Hills", "Unit 3", "MM12-68", "ice wedge", "2.50", ">25,655", "25,700", "-229.9"],
            ["Black Hills", "Unit 3", "MM12-69", "segregated ice", "1.30", "26,000", "mixing btwn units", "-227.5"],
            ["Black Hills", "Unit 3", "MM12-70", "hand sample", "0.50", "26,775", "unclear", "-210.9"],
            ["Black Hills", "Unit 3", "MM12-71", "hand sample", "1.30", "26,470", "mixing btwn units", "-222.3"]]
Q_ORG = "Ages for the organic materials were interpolated between dated macrofossils."
Q_WAT = "Estimation of the age of pore waters is calculated based on aggradation rates and active layer depths"


def test_mahony_labels_derived_ages_and_materials():
    """Mahony 2015 Appendices A and D (R5 literature_514/524/531/557/637/638/643): the sample is the Sample column (not Site); 'Age of organics'
    is an age-model age unless the sample is dated in Appendix A; 'Age of waters' is computed; the Material cell names the sample; an Appendix D
    page without a model mapping is built from a person's mapping, and 'Age of waters' is kept although words fill some of its cells."""
    ta, td = table("p193t1", 193, MAHONY_A), table("p199t2", 199, MAHONY_D)
    ma = mapping([1, 2], [col(3, "Cal yr BP (mean)", "radiocarbon_age"), col(6, "14C date", "radiocarbon_age"), col(7, "±", "radiocarbon_age_error")],
                 id_col=1, material="MAT_ORG")
    ovr = {"p193t1": {"header_rows": [1, 2], "id_col": 2, "feature_col": 1, "fill_down_cols": [], "depth": {},
                      "columns": [col(3, "Cal yr BP (mean)", "calibrated_age", "Cal yr BP"), col(6, "14C date", "radiocarbon_age"), col(7, "±", "radiocarbon_age_error"),
                                  col(10, "Material", "dated_material")],
                      "verify": yes(3, 6, 7, 10), "material": None},
           "p199t2": {"table_type": "sample_data", "header_rows": [1], "id_col": 3, "feature_col": 1, "fill_down_cols": [], "depth": {}, "material": None,
                      "columns": [col(6, "Age of organics (cal yrs BP)", "calibrated_age", "cal yrs BP"), col(7, "Age of waters (cal yrs BP)", "calibrated_age", "cal yrs BP"),
                                  col(8, "δ2H (‰)", "d2h_water", "‰")],
                      "verify": yes(6, 7, 8),
                      "derived_cols": [{"col": 6, "variable": "age_unspecified", "why": "age-depth model", "quote": Q_ORG, "page": 141, "dated_in": ["p193t1"]},
                                       {"col": 7, "variable": "age_unspecified", "why": "pore-water age", "quote": Q_WAT, "page": 141}]}}
    pages = pages_with([(141, Q_ORG + " " + Q_WAT)])
    d = Doc("lit:LIT-r5mahony", [(ta, ma, yes(3, 6, 7)), (td, None, None)], pages=pages, overrides=ovr)
    assert "MM12-74" in d.labels() and "Black Hills" not in d.labels(), d.labels()
    org = [x for x in d.meas_list("MM12-74") if x["variable_as_given"].startswith("Age of organics")]
    assert len(org) == 1 and org[0]["variable_code"] == "age_unspecified" and org[0]["is_derived"] == 1 and "model" in org[0]["derivation"], org
    dated = [x for x in d.meas_list("MM12-75") if x["source_locator"].startswith("p199")]
    # (source-complete review, 2026-10-27) the dated age that Appendix D repeats from Appendix A is loaded once (from p193), not a second time from p199
    cal = [x for x in d.meas_list("MM12-75") if x["variable_code"] == "calibrated_age" and x["value_as_given"] == "27,220"]
    assert len(cal) == 1 and not cal[0]["is_derived"] and cal[0]["source_locator"].startswith("p193"), cal
    assert any(x["variable_code"] == "age_unspecified" and x["value_as_given"] == "26,755" and x["is_derived"] == 1 for x in dated), dated
    assert d.sample("MM12-68")["material_type_code"] == "MAT_ICE" and d.sample("MM12-69")["material_type_code"] == "MAT_ICE"
    assert d.sample("MM12-74")["material_type_code"] == "MAT_CORE" and d.sample("MM12-67")["material_type_code"] == "MAT_REMAINS"
    assert any(x["variable_code"] == "radiocarbon_age_error" and x["value_as_given"] == "810" for x in d.meas_list("MM12-75"))
    assert d.ctx.mappings_corrected["person's column kept below the validator's numeric share (round 5)"] == 1


def test_hemisphere_override_and_unclosed_review_name():
    """Mahony 2015 Table 3-1 p47 prints '138° 55.794'' without W (the thesis states 139° W on p15); a review label cut at its ';' left
    'Lucky Lady II (feature or sample label' as a site name."""
    q = "located in close proximity to Dawson City, Yukon (64° 3’ 35.8” N, 139° 24’ 39.02” W)."
    t = table("p47t1", 47, [["Locality", "Elevation (m)", "Latitude", "Longitude"], ["Black Hills", "634", "63° 30.769'", "138° 55.794'"],
                            ["Lucky Lady II", "615", "63° 44.225'", "138° 51.368'"]])
    m = mapping([1], [], id_col=1, lat_col=3, lon_col=4, ttype="site_coordinates")
    d = Doc("lit:LIT-r5hemi", [(t, m, None)], pages=pages_with([(15, q)]), overrides={"p47t1": {"hemisphere": {"lon": "W", "quote": q, "page": 15}}})
    p = d.db.site_points["blackhills"]
    assert p["lon"] < -138.9 and p["lat"] > 63.5, p
    v = {"review_line": 362, "basis": "document_table", "proposed_lat": "63.737083", "proposed_lon": "-138.856133", "proposed_unc_m": "10",
         "site_name_as_stored": "Klondike goldfields", "site_label_as_given": "Lucky Lady II (feature or sample label; 'Lucky Lady 2' in Unit tables)",
         "split_needed": "yes: one site per locality", "evidence": "'Lucky Lady II 63° 44.225''", "note": ""}
    assert X.DocBuilderR4.apply_review(d.db, v, None, "Lucky Lady 2")["site_name"].endswith("label")                      # the fault
    assert d.db.apply_review(v, None, "Lucky Lady 2")["site_name"] == "Lucky Lady II"


# ---------------------------------------------------------------------------------------------------------------
# headings and units
# ---------------------------------------------------------------------------------------------------------------
def test_spanning_unit_reaches_the_columns_of_its_span():
    """Utting 2012 Table 4-3 (R5 fixcheck_029/073/108/114): 'Concentrations in ppm' is copied into four slots (Na .. Cl) of a span over Ca .. DIC;
    SO4 and the others got no unit."""
    t = table("p121t1", 121, [["", "SC", "Ca2+", "K+", "Na+", "Cl-", "NO3-", "SO42-", "δ 13C"],
                              ["Location", "", "", "", "", "", "", "", ""],
                              ["", "μS/cm", "", "", "Concentrations in ppm", "Concentrations in ppm", "", "", "DICVPDB"],
                              ["S4", "295", "43.8", "1.2", "4.4", "1.7", "1.2", "12.0", "-11.3"],
                              ["S5", "301", "40.1", "1.1", "4.0", "1.5", "1.0", "11.1", "-11.0"]])
    m = mapping([1, 2, 3], [col(3, "Ca2+", "ca"), col(8, "SO42-", "so4"), col(6, "Cl- Concentrations in ppm", "cl", "ppm")], id_col=1, material="MAT_WATER_REF")
    r4 = Doc("lit:LIT-r5span", [(t, m, yes(3, 6, 8))], builder=X.DocBuilderR4).meas("S4")
    assert r4["so4"]["unit_as_given"] is None                                                  # the fault
    me = Doc("lit:LIT-r5span", [(t, m, yes(3, 6, 8))]).meas("S4")
    assert me["so4"]["unit_as_given"] == "ppm" and me["ca"]["unit_as_given"] == "ppm", me


def test_interleaved_heading_and_label():
    """Malone 2013 '( m S g O /4L )' is 'SO4 (mg/L)' (R5 fixcheck_076/081/083); Pumple 2016 'BH1(b2oBt‐)3 85' is 'BH12B-385' with '(bot)'
    (R5 literature_627)."""
    assert X.r5_deinterleave("( m S g O /4L )") == ("SO4", "mg/L")
    assert X.r5_deinterleave("(m N g O /3L )") == ("NO3", "mg/L")
    assert X.r5_deinterleave("Cl (mg/L)") is None
    assert X.r5_label_deinterleave("BH1(b2oBt‐)3 85") == "BH12B-385"
    assert X.r5_label_deinterleave("BH12E-259 (bot)") is None and X.r5_label_deinterleave("BH12B-121") is None
    t = table("p83t1", 83, [["Sample name", "Cl (mg/L)", "(m S g O /4L )"], ["FMM-2", "5.53", "2167.29"], ["FMM-8", "7.20", "1489.37"]])
    m = mapping([1], [col(2, "Cl (mg/L)", "cl", "mg/L"), col(3, "(m S g O /4L )", "so4")], id_col=1)
    me = Doc("lit:LIT-r5malone", [(t, m, yes(2, 3))]).meas("FMM-2")
    assert me["so4"]["unit_as_given"] == "mg/L" and me["so4"]["value_norm"] == 2167.29, me["so4"]


def test_wet_basis_ice_fractions_and_row_variables():
    """Jongejans 2017 Table A.1 (R5 literature_507/519/523/543/561/607/613): absolute ice content per wet mass (eq. 1), dry bulk density computed
    for the exposures (eq. 2a, derived) and measured for the lake core, mass-specific susceptibility (volume for the lake core), vol% fractions
    printed as fractions of 1."""
    q_ice = "Absolute ice content [wt%] = wet weight – dry weight wet weight"
    q_bd = "the bulk density (BD) [103 kg m-3] of the exposure samples was calculated using Equation 2a"
    q_dry = "BD [103 kg m-3] = dry weight volume"
    q_sus = "The unit is [10-8 m3 kg-1] but is referred to as"
    t = table("p77t1", 77, [["Sample ID", "Depth", "Magn. suscep.", "Absolute ice content", "Bulk density", "Clay"],
                            ["", "[cm]", "SI-system", "[wt%]", "[103 kg m-3]", "[vol%]"],
                            ["BAL16-B4-15", "355", "30.6", "29.4", "1.20", "0.3"], ["BAL16-B4-16", "385", "35.1", "27.2", "1.27", "0.2"],
                            ["BAL16-B4-17", "410", "16.7", "34.1", "1.06", "0.2"], ["BAL16-UPL1-L1-1", "1", "17.4", "", "0.41", "0.1"]])
    m = mapping([1, 2], [col(3, "Magn. suscep. SI-system", "magnetic_susceptibility_mass"), col(4, "Absolute ice content [wt%]", "ice_content_gravimetric", "wt%"),
                         col(5, "Bulk density [103 kg m-3]", "dry_bulk_density", "103 kg m-3"), col(6, "Clay [vol%]", "grain_size_class_fraction", "vol%")],
                id_col=1, depth={"value_col": 2, "unit": "cm"})
    ovr = {"p77t1": {"unit_cols": {"3": {"unit": "10-8 m3 kg-1", "quote": q_sus, "page": 23}},
                     "column_vars": [{"col": 4, "variable": "ice_content_gravimetric", "basis": "wet", "basis_quote": q_ice, "basis_page": 27, "why": "eq. 1"},
                                     {"col": 5, "variable": "dry_bulk_density", "basis": "dry", "basis_quote": q_dry, "basis_page": 27, "why": "eq. 2"}],
                     "derived_cols": [{"col": 5, "label_rx": "^BAL16-B\\d", "why": "BD = (1 - porosity) x 2.65", "quote": q_bd, "page": 27}],
                     "fraction_cols": [{"col": 6, "why": "fractions of 1 under [vol%]"}],
                     "row_vars": [{"col": 3, "label_rx": "UPL1", "variable": "magnetic_susceptibility_volume", "unit": "SI", "why": "split-core logger"}]}}
    pages = pages_with([(23, q_sus), (27, q_ice + " " + q_bd + " " + q_dry)])
    d = Doc("lit:LIT-r5jong", [(t, m, yes(3, 4, 5, 6))], pages=pages, overrides=ovr)
    ex, lake = d.meas("BAL16-B4-15"), d.meas("BAL16-UPL1-L1-1")
    assert ex["ice_content_gravimetric_wet"]["value_num"] == 29.4, ex
    assert ex["dry_bulk_density"]["is_derived"] == 1 and lake["dry_bulk_density"]["is_derived"] == 0, (ex, lake)
    assert ex["magnetic_susceptibility_mass"]["unit_as_given"] == "10-8 m3 kg-1" and lake["magnetic_susceptibility_volume"]["unit_as_given"] == "SI"
    assert ex["grain_size_class_fraction"]["value_norm"] == 30.0 and "[fraction_pct]" in ex["grain_size_class_fraction"]["qc_note"]


# ---------------------------------------------------------------------------------------------------------------
# rows: stacked cells, sub-samples, depth over three lines
# ---------------------------------------------------------------------------------------------------------------
def test_core_log_subsamples_and_stacked_rows():
    """BzPM 0725 Appendix A.3 (R5 literature_536/562/575/624/646): from/to depths of run and sub-sample, the sub-sample number joined to the label,
    a depth reference; a row of four stacked printed rows is not loaded."""
    q = "The lake bottom, where the sediment core started, was at 510 cm depth."
    t = table("p247t1", 247, [["PG-No", "Length [cm]", "Depth [cm]", "Depth [cm]", "Sample [cm]", "Sample [cm]", "Sample [cm]", "Packing type", "Cryo- structure"],
                              ["", "", "from to", "from to", "No from to", "No from to", "No from to", "", ""],
                              ["PG2410-05", "115", "365", "480", "", "", "", "whirlpak", "unfrozen"],
                              ["PG2410-05", "", "", "", "-1", "365", "375", "whirlpak", "unfrozen"],
                              ["PG2410-05", "", "", "", "-2", "375", "395", "whirlpak", "unfrozen"],
                              ["PG2411-03 PG2411-03 PG2411-03", "", "", "", "-1 1120 1135 -2 1135 1155", "-1 1120 1135", "-2 1135 1155", "whirlpak whirlpak",
                               "unfrozen unfrozen half frozen"]])
    m = mapping([1, 2], [col(9, "Cryo- structure", "cryostructure")], id_col=1, feature_col=1, material="MAT_SED")
    ovr = {"p247t1": {"positions": [{"top_col": 6, "bottom_col": 7, "unit": "cm", "axis": "depth_below_surface", "quote": q, "page": 139, "why": "test"}],
                      "subsample_cols": {"no": 5, "from": 6, "to": 7, "run_from": 3, "run_to": 4},
                      "depth_reference": {"text": "below the ice surface", "quote": q, "page": 139}}}
    d = Doc("bzpm:r5test725", [(t, m, yes(9))], pages=pages_with([(139, q)]), overrides=ovr)
    assert sorted(d.labels()) == ["PG2410-05", "PG2410-05-1", "PG2410-05-2"], d.labels()
    p = d.positions("PG2410-05-2")[0]
    assert (p["top"], p["bottom"], p["unit"]) == (375.0, 395.0, "cm") and "ice surface" in p["reference"], p
    run = d.positions("PG2410-05")[0]
    assert (run["top"], run["bottom"]) == (365.0, 480.0), run
    assert d.ctx.rows_skipped["printed rows stacked into one cell block (the id repeated in one cell): not loaded, re-extraction (round 5)"] == 1


def test_depth_cell_over_three_lines():
    """Lupachev 2025 Table 1 (R5 literature_537): '9−50' / '(40' / 'cm)' with the values on the last line; only 'cm)' was read."""
    t = table("p6t1", 6, [["Index", "Soil horizon material", "Depth, cm", "Total carbon, %"], ["BTG−23−08", "hi", "2−9", "6.0"],
                          ["Cryosol", "", "9−50", ""], ["", "", "(40", ""], ["", "sd (2)", "cm)", "0.3"], ["", "cm-gl", "50−80", "0.3"]])
    m = mapping([1], [col(4, "Total carbon, %", "total_carbon", "%")], id_col=2, depth={"value_col": 3, "unit": "cm"}, material="MAT_SED")
    d = Doc("lit:LIT-r5lupa", [(t, m, yes(4))])
    vals = [(p["value"], p["top"], p["bottom"]) for p in d.rows("position")]
    assert (40.0, None, None) in vals, vals
    assert any("horizon 9-50 cm, the sample at 40 cm" in (p.get("note") or "") for p in d.rows("position"))


def test_summary_table_and_numbers_split_by_a_space():
    """Subedi 2017 Appendix F (R5 literature_534/649) is a summary table by override; a carbon cell '71. 0' (Pumple p221 text layer) is not a 71 %
    organic carbon for the material rule."""
    over = json.load(open(ROOT / "hpc" / "extract_mapping_overrides.json", encoding="utf-8"))
    assert all(over[f"lit:LIT-81cda22232|p{p}t1"]["table_type"] == "summary_statistics" for p in (179, 180, 181))
    t = table("p221t1", 221, [["Sample #", "TOC (%)", "N (%)"], ["BH12B-583-17-MID", "71. 0", "0.05"], ["BH12B-600", "1.2", "0.06"]])
    m = mapping([1], [col(3, "N (%)", "total_nitrogen", "%")], id_col=1, material="MAT_SED")
    d = Doc("lit:LIT-r5split", [(t, m, yes(3))])
    assert d.sample("BH12B-583-17-MID")["material_type_code"] == "MAT_SED"


def test_round5_override_quotes_in_the_documents():
    """Every quote of a round-5 override is in its document's stored page text (Albedo only)."""
    work = Path(os.environ.get("DATA", "")) / "extract_tables" / "tables"
    over = json.load(open(ROOT / "hpc" / "extract_mapping_overrides.json", encoding="utf-8"))
    r5 = [(k, v) for k, v in over.items() if not k.startswith("_") and "R5" in (v.get("_why") or "") + json.dumps(v, ensure_ascii=False)]
    checked = 0
    for k, v in r5:
        doc = k.split("|")[0]
        f = work / f"{L.safe_name(doc)}.json"
        if not f.exists():
            print(f"SKIP quote check {doc}: tables file not here")
            continue
        pages = Path(json.load(open(f, encoding="utf-8"))["text_path"]).read_text(encoding="utf-8", errors="replace").split("\f")
        idx = LL.TextIndex(pages)
        quotes = []
        for key in ("unit_cols", "basis_cols"):
            for z in (v.get(key) or {}).values():
                quotes.append((z.get("quote") or z.get("basis_quote"), z.get("page") or z.get("basis_page")))
        for key in ("derived_cols", "column_vars", "positions"):
            for z in v.get(key) or []:
                if z.get("quote") or z.get("basis_quote"):
                    quotes.append((z.get("quote") or z.get("basis_quote"), z.get("page") or z.get("basis_page")))
        for key in ("hemisphere", "depth_reference"):
            if (v.get(key) or {}).get("quote"):
                quotes.append((v[key]["quote"], v[key].get("page")))
        for q, pg in quotes:
            assert idx.has_quote(q, pg)[0], (k, pg, q)
            checked += 1
    print(f"   {checked} round-5 override quotes found in their documents")


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:                                       # noqa: BLE001
                import traceback
                fails += 1
                print(f"FAIL {name}: {type(e).__name__}: {str(e)[:600]}")
                traceback.print_exc(limit=3)
    print(f"{fails} failed")
    sys.exit(1 if fails else 0)
