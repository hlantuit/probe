"""Offline tests of the literature table loader (hpc/extract_tables_load.py, extract_tables_common.py, extract_mapping_overrides.json) for the faults of
audit round 2. Every fixture is built from the cells of a round-2 packet
(literature_*.json, occurrence.extra_as_given) and the page of the PDF the verdicts cite; the model's mapping is
re-created as the packet's measurements show it. Each table goes through the real stages: DocBuilder.collect_mappings (validate_mapping, verdicts,
post_validate) and build_table, so headings, units, positions, variables and features are checked as the loader builds them. No database, no network.

    python -B hpc/tests/test_literature_round2.py          (PASS / FAIL per check, exit code 1 on any failure)
    python -B -m pytest hpc/tests/test_literature_round2.py
The quotes of the overrides are also checked against the PDFs when pdf_r2 and pymupdf are available (else skipped)."""
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hpc"))
sys.path.insert(0, str(ROOT / "schema"))
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables_common as C          # noqa: E402
import extract_tables_llm as LL            # noqa: E402
import extract_tables_load as L            # noqa: E402

VOCAB = LL.load_vocab()
GAZ_POINT = {"lat": 69.0, "lon": -139.0, "lat_s": "69.0", "lon_s": "-139.0", "name": "test place", "accuracy": "place_name_only", "unc": 5000.0,
             "basis": "class_default_convention"}


# ---------------------------------------------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------------------------------------------
def table(tid, page, cells, caption="", notes="", preamble=None, merged=False, label=""):
    nr, nc = len(cells), max(len(r) for r in cells)
    cells = [list(r) + [""] * (nc - len(r)) for r in cells]
    return {"table_id": tid, "page": page, "index": int(tid.split("t")[-1]), "cells": cells, "caption": caption, "notes": notes, "label": label,
            "preamble": preamble or [], "merged": merged, "kind": "pdf_rules" if preamble else "pdf",
            "stats": {"n_rows": nr, "n_cols": nc, "n_nonempty": sum(1 for r in cells for c in r if c)}}


def col(c, header, variable, unit=None, **kw):
    return dict({"col": c, "header": header, "variable": variable, "unit": unit}, **kw)


def mapping(header_rows, columns, id_col=None, feature_col=None, depth=None, material=None, feature_kind="core", ttype="sample_data", **kw):
    return dict({"table_type": ttype, "reason": "test", "header_rows": header_rows, "id_col": id_col, "feature_col": feature_col, "fill_down_cols": [],
                 "depth": depth or {}, "columns": columns, "material": material, "feature_kind": feature_kind, "site": {}}, **kw)


class Doc:
    """One document through collect_mappings and build_table. tables: [(table, mapping, verify or None)]."""

    def __init__(self, doc_id, tables, pages=None, lang="en", doi="", md5=None, ctx=None, gazetteer=True):
        self.ctx = ctx or L.Ctx()
        if gazetteer:
            self.ctx.gazetteer[(doc_id, "")] = GAZ_POINT
        tj = {"tables": [t for t, m, v in tables], "route": "pdf", "md5": md5}
        recs = {LL.mapping_key(doc_id, t): {"mapping": m, "verify": v} for t, m, v in tables}
        meta = {"doc_id": doc_id, "doi": doi, "language": lang, "authors": "Test, A.", "year": "2020", "title": "test"}
        self.db = L.DocBuilder(self.ctx, meta, tj, pages or [""] * 400, recs)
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

    def rows(self, kind):
        return [x for b in self.bundles for x in b.d.get(kind, [])]

    def sample(self, label):
        hit = [s for s in self.rows("sample") if s["label"] == label]
        assert len(hit) == 1, f"{len(hit)} samples labelled {label!r}: {[s['label'] for s in self.rows('sample')]}"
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


def pages_with(quotes):
    """Page texts holding the quotes the overrides cite, at their pages (the real PDF text is checked by test_override_quotes_in_pdfs)."""
    pages = [""] * 400
    for pg, q in quotes:
        pages[pg - 1] += " " + q
    return pages


PUMPLE = "lit:LIT-a3c17d4fba"
PUMPLE_PAGES = pages_with([(32, "vacuum sealed in a clear plastic bag using a Food Saver vacuum sealer (V2244), and labeled according to the borehole and "
                                "range of depth covered by the sample.")])


# ---------------------------------------------------------------------------------------------------------------
# 1. depths
# ---------------------------------------------------------------------------------------------------------------
def test_pumple_isotope_depths():
    """App. D (literature_501/529/587 and p217 BH13B): '(433-443)' on depth_below_surface (the model said core top); a printed '13' outside the
    label's (127-133) gives way to the label; a single printed depth stays."""
    head = ["Site", "Epoch", "Sample", "Depth (cm)", "δ H (‰)", "δ 18O (‰)", "d‐excess (‰)"]
    t = table("p211t1", 211, [head,
                              ["BH11", "Holocene", "BH11‐443 (433‐443)", "(433‐443)", "‐160.39", "‐19.15", "‐7.16"],
                              ["BH13B", "Holocene", "BH13B‐157 (127‐133)", "13", "‐166.40", "‐20.73", "‐0.57"],
                              ["BH12E", "Holocene", "BH12E‐152‐4‐1top", "130", "‐176.90", "‐22.45", "2.70"],
                              ["BH13", "Holocene", "BH13‐221 (195‐200)", "197", "‐164.29", "‐20.42", "‐0.92"]])
    m = mapping([1], [col(5, "δ H (‰)", "d2h_water", "‰"), col(6, "δ 18O (‰)", "d18o_water", "‰"), col(7, "d‐excess (‰)", "d_excess", "‰")],
                id_col=3, feature_col=1, depth={"value_col": 4, "unit": "cm", "axis": "depth_below_core_top"}, feature_kind="borehole")
    d = Doc(PUMPLE, [(t, m, None)], pages=PUMPLE_PAGES)
    p = d.positions("BH11‐443 (433‐443)")
    assert len(p) == 1 and (p[0]["axis"], p[0]["top"], p[0]["bottom"], p[0]["unit"]) == ("depth_below_surface", 433.0, 443.0, "cm"), p
    p = d.positions("BH13B‐157 (127‐133)")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["axis"]) == (127.0, 133.0, "depth_below_surface"), p
    assert "outside the interval the label prints" in p[0]["note"], p[0]["note"]
    p = d.positions("BH12E‐152‐4‐1top")
    assert len(p) == 1 and p[0]["value"] == 130.0 and p[0]["axis"] == "depth_below_surface", p
    p = d.positions("BH13‐221 (195‐200)")
    assert len(p) == 1 and p[0]["value"] == 197.0, p                                    # 197 lies in 195-200: the printed depth stays


def test_pumple_grain_size():
    """App. B (literature_500/505/515/550/551/557): every sieve class a grain_size_class_fraction ('>425um' was sand_fraction, '>150um', '>75um',
    '>45um' not loaded); '>2mm' stays gravel; depths from the labels: (262-274) cm, 'BH12-193' and 'BH12E-259 (bot)' an inferred bottom."""
    head = ["Sample #", ">2mm (%)", ">425um (%)", ">150um (%)", ">75um (%)", ">45um (%)", "<45um (%)", "Dry Bulk Weight (g)"]
    t = table("p203t1", 203, [head,
                              ["BH12‐193", "0", "2", "3", "5", "7", "83", "151.7"],
                              ["BH17‐274 (262‐274)", "1", "2", "4", "8", "31", "53", "382.3"],
                              ["BH12E‐259 (bot)", "3", "2", "2", "5", "35", "54", "240.2"]])
    m = mapping([1], [col(2, ">2mm (%)", "gravel_fraction", "%"), col(3, ">425um (%)", "sand_fraction", "%"), col(7, "<45um (%)", "grain_size_class_fraction", "%")],
                id_col=1, feature_kind="borehole")
    d = Doc(PUMPLE, [(t, m, None)], pages=PUMPLE_PAGES)
    ms = d.meas_list("BH12‐193")
    by = {(x["variable_code"], x["variable_as_given"]): x["value_as_given"] for x in ms}
    assert by == {("gravel_fraction", ">2mm (%)"): "0", ("grain_size_class_fraction", ">425um (%)"): "2", ("grain_size_class_fraction", ">150um (%)"): "3",
                  ("grain_size_class_fraction", ">75um (%)"): "5", ("grain_size_class_fraction", ">45um (%)"): "7",
                  ("grain_size_class_fraction", "<45um (%)"): "83"}, by
    assert not any(x["variable_code"] == "sand_fraction" for x in d.rows("measurement"))
    p = d.positions("BH17‐274 (262‐274)")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"], p[0]["axis"], p[0]["basis"]) == (262.0, 274.0, "cm", "depth_below_surface", "as_given"), p
    for lab, bot in (("BH12‐193", 193.0), ("BH12E‐259 (bot)", 259.0)):
        p = d.positions(lab)
        assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["value"], p[0]["basis"]) == (None, bot, None, "inferred"), p
        assert "core run" in p[0]["derivation"], p[0]["derivation"]


def test_pumple_appendix_e_and_ice_volume():
    """App. E (literature_546/563): '% C' total_carbon, bulk d13C and C:N not loaded, 'BH12-74-65-70' = 65-70 cm. App. A (literature_547/573):
    'Ice volume content (%)' volumetric."""
    head = ["Sample", "Epoch", "Sample weight (mg)", "% N", "δ 15N (‰)", "% C", "δ 13C (‰)", "C:N"]
    t = table("p220t2", 220, [head,
                              ["BH12‐74‐65‐70", "Holocene", "19.519", "0.81", "2.03", "14.76", "‐25.98", "18.2"],
                              ["BH12B‐421‐12‐Top", "Holocene", "39.943", "0.10", "3.41", "1.15", "‐25.02", "12.1"]])
    m = mapping([1], [col(4, "% N", "total_nitrogen", "%"), col(5, "δ 15N (‰)", "d15n_bulk", "‰"), col(6, "% C", "total_organic_carbon", "%"),
                      col(7, "δ 13C (‰)", "d13c_toc", "‰"), col(8, "C:N", "toc_tn_ratio_mass")], id_col=1, feature_kind="borehole")
    t2 = table("p196t1", 196, [["Sample", "Total weight (wet) (g)", "Total volume (cm3)", "Dry weight (g)", "Ice volume content (%)"],
                               ["BH13‐221a", "397.4", "423", "68.8", "85"], ["BH13‐335", "‐", "‐", "‐", "99"], ["BH13‐303", "400", "410", "100", "64"]])
    m2 = mapping([1], [col(5, "Ice volume content (%)", "ice_content_unspecified", "%")], id_col=1, feature_kind="borehole")
    d = Doc(PUMPLE, [(t, m, None), (t2, m2, None)], pages=PUMPLE_PAGES)
    v = d.meas("BH12‐74‐65‐70")
    assert set(v) == {"total_nitrogen", "d15n_bulk", "total_carbon"}, set(v)
    assert v["total_carbon"]["value_as_given"] == "14.76" and "set by a person" in v["total_carbon"]["qc_note"]
    p = d.positions("BH12‐74‐65‐70")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["axis"]) == (65.0, 70.0, "depth_below_surface"), p
    assert d.positions("BH12B‐421‐12‐Top")[0]["bottom"] == 421.0
    v = d.meas("BH13‐221a")
    assert set(v) == {"ice_content_volumetric"} and v["ice_content_volumetric"]["value_as_given"] == "85", v
    assert "basis volume printed in the heading" in v["ice_content_volumetric"]["qc_note"]


def test_pumple_duplicate_not_built():
    """R2-65: the copy without DOI (override duplicate_of) is not built; byte-identical files are built once by md5."""
    t = table("p203t1", 203, [["Sample #", ">2mm (%)", "<45um (%)"], ["BH12‐74", "1", "61"], ["BH12‐193", "0", "83"]])
    m = mapping([1], [col(2, ">2mm (%)", "gravel_fraction", "%"), col(3, "<45um (%)", "grain_size_class_fraction", "%")], id_col=1)
    d = Doc("lit:LIT-9b8585af68", [(t, m, None)])
    assert not d.db.accepted and d.db.report.get("duplicate_of") == PUMPLE
    ctx = L.Ctx()
    a = Doc("lit:LIT-test0001", [(t, m, None)], md5="abc", doi="10.1/x", ctx=ctx)
    b = Doc("lit:LIT-test0002", [(t, m, None)], md5="abc", ctx=ctx)
    assert a.db.accepted and not b.db.accepted and b.db.report["duplicate_of"] == "lit:LIT-test0001"


def test_label_depth_tail_and_mean_depth_without_decimals():
    """Schirrmeister 2026 Table 2 (literature_509/534/538/592/612): the mean depth lost its decimal points ('43', '0665'); the label's interval
    is used (and replaces a printed depth outside it). Wolter 2017 Table S3.2 (literature_549): 'PG 2108 34-34.5 cm'."""
    head = ["Lab no.", "Sample Label", "mean depth (m)", "age (yr BP)", "±(yr)", "cal yr BP mean"]
    rows = [["AWI 9192.1.1", "Bbg 19 4.2-4.4", "43", "7164", "54", "7980"], ["IGAN 5180", "GD-1_0.66-0.67", "0665", "4160", "60", "4680"],
            ["IGANAMS*5184", "GD 1 3.20-3.45", "3325", "14520", "40", "17690"], ["AWI 2877.1.1", "Bbg 8/17", "375", "6674", "52", "7520"]]
    m = mapping([1], [col(4, "age (yr BP)", "radiocarbon_age", "yr BP"), col(5, "±(yr)", "radiocarbon_age_error", "yr"), col(6, "cal yr BP mean", "calibrated_age", "cal yr BP")],
                id_col=1, feature_col=2, depth={"value_col": 3, "unit": "m"})           # as loaded: the lab number is the label, 'Sample Label' the feature
    for verdict in ("no", "yes"):
        d = Doc("lit:LIT-bf553defe7", [(table("p20t1", 20, [head] + rows), m, {"depth": {"verdict": verdict, "why": "test"}})])
        for lab, tb in (("AWI 9192.1.1", (4.2, 4.4)), ("IGAN 5180", (0.66, 0.67)), ("IGANAMS*5184", (3.2, 3.45))):
            p = d.positions(lab)
            assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"], p[0]["axis"]) == (*tb, "m", "depth_below_surface"), (verdict, p)
        if verdict == "yes":
            assert "outside the interval" in d.positions("AWI 9192.1.1")[0]["note"]
            assert d.positions("AWI 2877.1.1")[0]["value"] == 375.0           # no label interval: the printed value stays (open: Table S2)
        else:
            assert d.positions("AWI 2877.1.1") == []
    t = table("p153t2", 153, [["Sample ID", "Radiocarbon age (yrs. BP)", "Dated material"], ["PG 2108 34-34.5 cm", "1205 ± 32", "moss"],
                              ["PG 2108 50-51 cm", "1405 ± 30", "moss"]])
    d = Doc("lit:LIT-0e3a064cb5", [(t, mapping([1], [col(2, "Radiocarbon age (yrs. BP)", "radiocarbon_age", "yrs. BP")], id_col=1), None)])
    p = d.positions("PG 2108 34-34.5 cm")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"]) == (34.0, 34.5, "cm"), p
    for lab in ("BH12-193", "1006-03", "15-M-11", "B17-S2-AMS4-1"):                    # ids are never depths
        assert L._LABEL_TAIL.search(lab) is None or not (L._LABEL_TAIL.search(lab).group(3) or "." in L._LABEL_TAIL.search(lab).group(0)), lab


def test_text_table_depth_from_preamble():
    """Subedi 2017 App. E (literature_528/615/643): a text table without heading cells; 'Depth (m)' printed above the grid gives the unit."""
    pre = ["Terrain Type", "Sample ID", "Depth (m)", "Mean Grain Size (µm)", "Sand (%)", "Silt (%)", "Clay (%)"]
    t = table("p178t1", 178, [["1006-03", "0.72–1.03", "12", "9", "83", "8"], ["2015-01", "0.95–1.15", "52", "49", "47", "4"],
                              ["2004-06", "3.45–3.95", "124", "72", "25", "3"], ["2026-01", "0.00–1.50", "64", "58", "39", "3"]], preamble=pre)
    m = mapping([], [col(3, "Mean Grain Size (µm)", "grain_size_mean", "µm"), col(4, "Sand (%)", "sand_fraction", "%"), col(5, "Silt (%)", "silt_fraction", "%"),
                     col(6, "Clay (%)", "clay_fraction", "%")], id_col=1, depth={"value_col": 2, "unit": "m"})
    d = Doc("lit:LIT-81cda22232", [(t, m, None)])
    for lab, tb in (("2015-01", (0.95, 1.15)), ("2004-06", (3.45, 3.95)), ("2026-01", (0.0, 1.5))):
        p = d.positions(lab)
        assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"]) == (*tb, "m"), p


def test_top_bottom_columns_with_person_unit():
    """Duguay 2013 Table K6 (literature_622/637): TOP / BOTTOM without a unit; the override's depth_unit (quote p346) makes them an interval."""
    t = table("p356t1", 356, [["BOREHOLE", "TOP", "BOTTOM", "% ICE", "Ground Ice Description"],
                              ["78-B-25", "0.5", "0.7", "", "Nbe"], ["78-B-25", "4.2", "4.4", "15-20", "Vx-Vr"], ["78-B-25", "5.2", "5.5", "10", "Nbe"]],
              caption="Table K6: Ground Ice Borehole Logs (HOBO Instrumented Boreholes)")
    m = mapping([1], [col(4, "% ICE", "ice_content_unspecified", "%"), col(5, "Ground Ice Description", "ice_type")], feature_col=1, feature_kind="borehole")
    d = Doc("lit:LIT-2ea7a200c9", [(t, m, None)], pages=pages_with([(346, "Light brown-grey to medium grey at 5.5 m. Light grey at 7.0 m.")]))
    ps = sorted((p["top"], p["bottom"], p["unit"]) for p in d.rows("position"))
    assert ps == [(0.5, 0.7, "m"), (4.2, 4.4, "m"), (5.2, 5.5, "m")], ps
    assert len(d.rows("sample")) == 3


def test_person_position_column_and_thousands_commas():
    """Murton 2021 Table 5 (literature_570): the depth heading lost its unit ('Depth surface)'): the override names the column (quote p10);
    '38,348 ± 236' is 38348, not 38.348 (R2-62)."""
    head = ["Sample ID", "Depth surface)", "Lab ID", "F14C", "14C age (14C yr BP)", "range (2σ) (cal yr BP )", "median age (cal yr BP)"]
    t = table("p10t1", 10, [head, ["B17-S2-AMS4-1", "11", "AWI-1689.2.1", "0.0084 ± 0.0002", "38,348 ± 236", "42,190–42,590", "42,390"],
                            ["22.6/C/2/8.5", "8.5", "Poz-79756", "n/r", "12,660 ± 50", "14,940–15,260", "15,090"],
                            ["B17-S2-Sed7", "2.3", "AWI-3025.1.1", "0.0992 ± 0.0013", "18,559 ± 106", "22,280–22,850", "22,470"]])
    m = mapping([1], [col(5, "14C age (14C yr BP)", "radiocarbon_age", "yr BP"), col(7, "median age (cal yr BP)", "calibrated_age", "cal yr BP")], id_col=1)
    d = Doc("lit:LIT-27e92217ff", [(t, m, None)], pages=pages_with([(10, "Table 5. ... Depth (m below ground surface)")]))
    p = d.positions("B17-S2-AMS4-1")
    assert len(p) == 1 and (p[0]["value"], p[0]["unit"], p[0]["axis"]) == (11.0, "m", "depth_below_surface"), p
    v = d.meas("B17-S2-AMS4-1")
    assert v["radiocarbon_age"]["value_num"] == 38348.0 and v["radiocarbon_age"]["uncertainty"] == 236.0, v["radiocarbon_age"]
    assert v["calibrated_age"]["value_num"] == 42390.0, v["calibrated_age"]


def test_comma_detection_by_language():
    """R2-62: '27,914' and '31,595' count as decimal commas only in a document whose language is known and not English."""
    cells = ["27,914±98", "31,595", "28,100", "30,050"]
    assert C.detect_comma_decimal(cells, "en") is False and C.detect_comma_decimal(cells) is False
    assert C.detect_comma_decimal(cells, "ru") is True
    assert C.detect_comma_decimal(["0,345", "12,3", "1,25"], "en") is True               # unambiguous decimal commas
    assert C.norm_number("27,914±98")["text"] == "27914"
    n = C.norm_number(">50,000")                                                         # R2-18: a censored date with a thousands comma
    assert n["kind"] == "value" and n["text"] == ">50000", n
    t = table("p6t1", 6, [["Laboratory ID", "Site ID", "14C age (BP)", "Median age (cal yr BP)"], ["UOC-0122", "IW-7", "27,914±98", "31,595"],
                          ["UOC-0123", "IW-7", "28,100±90", "32,050"]])
    m = mapping([1], [col(3, "14C age (BP)", "radiocarbon_age", "BP"), col(4, "Median age (cal yr BP)", "calibrated_age", "cal yr BP")], id_col=1, feature_col=2)
    d = Doc("lit:LIT-0b215771d4", [(t, m, None)])
    v = d.meas("UOC-0122")
    assert v["radiocarbon_age"]["value_num"] == 27914.0 and v["calibrated_age"]["value_num"] == 31595.0, v


# ---------------------------------------------------------------------------------------------------------------
# 2. units in headings
# ---------------------------------------------------------------------------------------------------------------
def test_age_units_and_calibrated_bounds():
    """Oksanen 2005 Table 1 (literature_633/635): '14C age BP1' has unit 'BP'; '1-σ max' was radiocarbon_age_error: it is the upper bound of the
    calibrated range, paired with '1-σ min' (R2-05/63); 'USI 1 / 40-50 cm' gives the depth. Pumple 'Cal yrs. BP' / '14C yrs. BP' (literature_567)."""
    head = ["Lab. No.", "Profile/depth", "δ13C", "14C age BP1", "Calibrated age BP2 Median probability", "Calibrated age BP2 1-σ min",
            "Calibrated age BP2 1-σ max", "Dated material"]
    t = table("p9t1", 9, [head, ["UtC-7402", "USI 1 / 40-50 cm", "-27.8", "315 ± 45", "387", "307", "435", "Sphagnum fuscum"],
                          ["UtC-7406", "USI 2 / 84-87 cm", "-28.8", "3490 ± 45", "3757", "3695", "3829", "Ledum leaves"]])
    m = mapping([1], [col(4, "14C age BP1", "radiocarbon_age"), col(5, "Calibrated age BP2 Median probability", "calibrated_age"),
                      col(7, "Calibrated age BP2 1-σ max", "radiocarbon_age_error")], id_col=1, feature_col=2, feature_kind="profile")
    d = Doc("lit:LIT-6579f72fb8", [(t, m, None)])
    ms = d.meas_list("UtC-7402")
    by = {(x["variable_code"], x["statistic"]): x for x in ms}
    assert by[("radiocarbon_age", "value")]["unit_as_given"] == "BP" and by[("radiocarbon_age", "value")]["value_num"] == 315.0
    assert by[("calibrated_age", "value")]["unit_as_given"] == "BP"
    rng = by[("calibrated_age", "range")]
    assert (rng["value_low"], rng["value_high"], rng["value_as_given"]) == (307.0, 435.0, "307 | 435"), rng
    assert not any(x["variable_code"] == "radiocarbon_age_error" for x in ms)
    p = d.positions("UtC-7402")
    assert len(p) == 1 and (p[0]["top"], p[0]["bottom"], p[0]["unit"]) == (40.0, 50.0, "cm"), p
    t2 = table("p210t1", 210, [["Sample", "Cal yrs. BP", "14C yrs. BP", "±", "Material"], ["BH12B‐264", "5465", "4720", "20", "wood"],
                               ["BH12B‐485", "8000", "7200", "25", "grass"]])
    d2 = Doc(PUMPLE, [(t2, mapping([1], [col(2, "Cal yrs. BP", "calibrated_age", "Cal yrs. BP"), col(3, "14C yrs. BP", "radiocarbon_age")], id_col=1), None)],
             pages=PUMPLE_PAGES)
    v = d2.meas("BH12B‐264")
    assert v["radiocarbon_age"]["unit_as_given"] == "yrs. BP" and v["calibrated_age"]["unit_as_given"] == "Cal yrs. BP", v


def test_spanning_unit_above_the_grid_and_text_unit():
    """Frappier 2017 Table A2 (literature_507): 'Concentration (ppm)' printed above Cl, SO4, NO3. Frank-Fahle 2013 Table 2 (literature_539/646/649):
    TOC without unit gets '%' from p51 (override unit_cols); the 1:2.5 slurry EC is not loaded as water EC (R2-78)."""
    t = table("p91t1", 91, [["Sample ID", "Sample Unit", "Cl−", "SO4−", "NO3−"], ["RS2-16-MI-44", "Unit 3", "1.34", "0.74", "0.02"],
                            ["RS2-16-MI-1", "Unit 1", "1.08", "18.35", "0.21"], ["RS2-16-MI-2", "Unit 1", "1.39", "17.18", "0.19"]],
              caption="Table A2 Major anions measurements results", preamble=["Concentration (ppm)"])
    m = mapping([1], [col(3, "Cl−", "cl"), col(4, "SO4−", "so4")], id_col=1, material="MAT_ICE")
    d = Doc("lit:LIT-26bd431939", [(t, m, None)])
    v = d.meas("RS2-16-MI-44")
    assert v["cl"]["unit_as_given"] == "ppm" and v["so4"]["unit_as_given"] == "ppm", v
    head = ["Name of polygon GPS coordinates", "Depth (cm)", "Water content (%)", "N (%)", "C (%)", "S (%)", "TOC", "pH", "Conductivity TRef. (µS.cm-1 25°C )"]
    t2 = table("p52t1", 52, [head, ["(MP)", "0-5", "79", "2.35", "33.36", "0.47", "31.76", "5.54", "45.7"],
                             ["N 69 28 23.7", "10-15", "80", "2.68", "42.69", "0.42", "39.20", "5.46", "38.6"],
                             ["W 139 01 11.0", "30-36", "78", "2", "35.96", "0.38", "34.57", "5.39", "57.2"]], caption="Table 2. Selected physico-chemical properties of the soils")
    m2 = mapping([1], [col(7, "TOC", "total_organic_carbon")], depth={"value_col": 2, "unit": "cm"})
    d2 = Doc("lit:LIT-c719af30ec", [(t2, m2, None)],
             pages=pages_with([(51, "Total organic carbon content (TOC) was high at all sites, ranging from 20 to 40%, with the exception")]), gazetteer=True)
    ms = d2.rows("measurement")
    toc = [x for x in ms if x["variable_code"] == "total_organic_carbon"]
    assert toc and all(x["unit_as_given"] == "%" for x in toc), toc
    assert not any(x["variable_code"] == "electrical_conductivity_water" for x in ms)
    assert d2.ctx.cols_kept_verbatim and any("slurry" in k for k in d2.ctx.cols_kept_verbatim)


# ---------------------------------------------------------------------------------------------------------------
# 3. variable meaning
# ---------------------------------------------------------------------------------------------------------------
def test_heading_basis_and_nd_not_determined():
    """Liebmann 2024 Table 1 (literature_522/591): 'Water content [vol.%]' volumetric; 'n.d' defined as not determined: no value, value_text,
    not censored (R2-64/81). Leins 2019 (literature_524/545): 'Dry Bulk Density' dry_bulk_density (R2-07)."""
    head = ["Landscape", "Horizon nomen- clature*", "Depth [cm]", "BD [g cm−3]", "Water content [vol.%]", "pH [H2O]"]
    t = table("p6t1", 6, [head, ["Wet", "Oi", "0–1", "n.d", "n.d", "n.d"], ["Intact", "He", "5–15", "0.13", "70.90", "6.09"],
                          ["Intact", "Hi", "15–25", "0.20", "65.10", "5.90"]], notes="*IUSS Working Group WRB (2015); n.d = not determined")
    m = mapping([1], [col(4, "BD [g cm−3]", "bulk_density_unspecified", "g cm−3"), col(5, "Water content [vol.%]", "water_content_unspecified", "%"),
                      col(6, "pH [H2O]", "ph_sediment", "pH")], id_col=2, feature_col=1, depth={"value_col": 3, "unit": "cm"}, feature_kind="pit")
    d = Doc("lit:LIT-2b847405ac", [(t, m, None)])
    v = d.meas("He")
    assert "water_content_volumetric" in v and v["water_content_volumetric"]["value_as_given"] == "70.90", v
    v = d.meas("Oi")
    for code in ("bulk_density_unspecified", "water_content_volumetric", "ph_sediment"):
        assert v[code]["value_num"] is None and v[code]["value_text"] == "n.d" and v[code]["censoring"] == "none", (code, v[code])
    t2 = table("p82t1", 82, [["Sample", "Dry Bulk Density (g/cm3)", "Description"], ["B17-MF-06", "1.54", "Slump Outflow"], ["B17-MF-10", "1.28", "x"]])
    d2 = Doc("lit:LIT-0e25d47944", [(t2, mapping([1], [col(2, "Dry Bulk Density (g/cm3)", "bulk_density_unspecified", "g/cm3")], id_col=1), None)])
    assert "dry_bulk_density" in d2.meas("B17-MF-06")


def test_luminescence_rows_and_assumed_d13c():
    """Kanevskiy 2011 Table 1 (literature_626): 'Type of analysis' TL -> osl_age, 14C rows stay radiocarbon_age (R2-55). Myers-Smith 2008
    Table 1 (literature_593/641): d13C -25 without +- is the assumed fractionation value: no value (R2-54)."""
    t = table("p7t1", 7, [["Depth, m", "Type of analysis", "Age", "Lab. number", "Material"], ["20.0", "TL", "34,700±2200", "Alpha-3290", "loess"],
                          ["17.4", "TL", "29,000±2500", "Alpha-3291", "loess"], ["12.1", "14C", "21,330±110", "Beta-1", "plant"]],
              notes="a 14C yr BP")
    m = mapping([1], [col(3, "Age", "radiocarbon_age", "yr BP")], depth={"value_col": 1, "unit": "m"})
    d = Doc("lit:LIT-e1404d17cd", [(t, m, None)])
    by_depth = {}
    for p in d.rows("position"):
        by_depth[p["value"]] = p["sample_id"]
    ms = {m_["sample_id"]: m_ for m_ in d.rows("measurement")}
    assert ms[by_depth[20.0]]["variable_code"] == "osl_age" and ms[by_depth[20.0]]["value_num"] == 34700.0, ms[by_depth[20.0]]
    assert ms[by_depth[12.1]]["variable_code"] == "radiocarbon_age"
    head = ["Transect Name", "Smpl. ID", "Depth (cm)", "δ13C (‰)", "14C age (BP)"]
    t2 = table("p5t1", 5, [head, ["North", "P26.34", "34", "−25", "< modern"], ["North", "P26.40", "40", "−25", "145±40"],
                           ["North", "P26.52", "52", "−27.31±0.15", "800±40"]],
               caption="Table 1. Radiocarbon results and the δ13C values used to correct for isotopic fractionation (Stuiver and Poach, 1977).")
    m2 = mapping([1], [col(4, "δ13C (‰)", "d13c_toc", "‰"), col(5, "14C age (BP)", "radiocarbon_age", "BP")], id_col=2, feature_col=1,
                 depth={"value_col": 3, "unit": "cm"})
    d2 = Doc("lit:LIT-43f29d35da", [(t2, m2, None)])
    a = d2.meas("P26.40")["d13c_toc"]
    assert a["value_num"] is None and a["value_text"] == "−25" and "assumed" in a["qc_note"], a
    assert d2.meas("P26.52")["d13c_toc"]["value_num"] == -27.31


def test_grain_columns_named_by_heading_and_label_swap():
    """Grinter 2017 Table 5 (literature_585): the Clay column mapped as sand_fraction is clay_fraction; the label is the Sample ID, not the
    horizontal distance (R2-103). A heading with two sieve classes is not loaded (merged heading cells)."""
    head = ["Sample ID", "Horizontal Distance (cm)", "Sand (%) (2mm-≥62.5um)a", "Silt (%) (62.5-≥3.9um)a", "Clay (%) (<3.9um)a", ">45um (%) >75um (%)"]
    t = table("p77t2", 77, [head, ["14-MG-5", "97.5", "24.25", "70.75", "5", "3"], ["14-MG-1", "10", "30", "60", "10", "4"],
                            ["14-MG-14", "150", "20", "70", "10", "5"]])
    m = mapping([1], [col(3, "Sand (%) (2mm-≥62.5um)a", "sand_fraction", "%"), col(4, "Silt (%) (62.5-≥3.9um)a", "silt_fraction", "%"),
                      col(5, "Clay (%) (<3.9um)a", "sand_fraction", "%"), col(6, ">45um (%) >75um (%)", "grain_size_class_fraction", "%")],
                id_col=2, feature_col=1, feature_kind="ice_body")
    d = Doc("lit:LIT-1f630f073c", [(t, m, None)])
    v = d.meas("14-MG-5")
    assert {k: x["value_as_given"] for k, x in v.items()} == {"sand_fraction": "24.25", "silt_fraction": "70.75", "clay_fraction": "5"}, v
    assert any("two sieve classes" in k for k in d.ctx.columns_dropped_by_guard)


def test_merged_numeric_cell_split():
    """Eickmeyer 2013 Table 2.2 (literature_520): '21.44 3.49' in one cell shifted every value left; the cell is split and the row moved back
    (each value checked against the cell it comes from); a row whose last cell is full is refused."""
    head = ["Lake", "ΣPCBs TOC", "ΣPCBs DW", "ΣCBzs TOC", "ΣCBzs DW", "ΣDDTs TOC", "ΣDDTs DW"]
    t = table("p47t1", 47, [head, ["14a", "21.44 3.49", "1.53", "0.25", "4.23", "0.69", ""], ["14b", "20.1", "3.2", "1.4", "0.22", "4.0", "0.6"],
                            ["14c", "19.0", "3.0", "1.1", "0.20", "3.9", "0.5"], ["14e", "17.0", "2.8", "1.0", "0.19", "3.7", "0.4"],
                            ["14d", "18.0 2.9", "1.0", "0.2", "3.5", "0.4", "9.9"]])
    m = mapping([1], [col(2, "ΣPCBs TOC", "pcb_sum"), col(3, "ΣPCBs DW", "pcb_sum"), col(6, "ΣDDTs TOC", "ddt_sum"), col(7, "ΣDDTs DW", "ddt_sum")], id_col=1)
    d = Doc("lit:LIT-257e314f9e", [(t, m, None)])
    got = sorted((x["source_locator"].split()[-1], x["value_as_given"]) for x in d.meas_list("14a"))
    assert got == [("2", "21.44"), ("3", "3.49"), ("6", "4.23"), ("7", "0.69")], got
    checks = {(c, g) for mid, doc, tid, r, c, g in d.ctx.built_measurements if r == 1}
    assert all(C.ws(t["cells"][1][c]) == g for c, g in checks), checks                # what the driver checks: the cell the value came from
    assert not [s for s in d.rows("sample") if s["label"] == "14d"]


# ---------------------------------------------------------------------------------------------------------------
# 4. rows and features
# ---------------------------------------------------------------------------------------------------------------
def test_side_by_side_with_feature_column():
    """Vasil'chuk 2019 Doklady Table 2 (literature_611): the right-hand 'Sample ID' was the feature column: the halves were merged (R2-04)."""
    head = ["Sample ID", "Absolute altitude, m", "δ18О, ‰", "Sample ID", "Absolute altitude, m", "δ18О, ‰"]
    t = table("p2t2", 2, [head, ["YuV-16S/ 63", "+6.0", "–24.46", "YuV-16S/ 68", "+6.0", "–23.69"],
                          ["YuV-16S/ 64", "+5.5", "–24.10", "YuV-16S/ 69", "+5.0", "–23.10"],
                          ["YuV-16S/ 65", "+5.0", "–24.00", "YuV-16S/ 70", "+4.5", "–23.50"]])
    m = mapping([1], [col(3, "δ18О, ‰", "d18o_water", "‰"), col(6, "δ18О, ‰", "d18o_water", "‰")], id_col=1, feature_col=4, feature_kind="ice_body",
                material="MAT_ICE")
    d = Doc("lit:LIT-f562091acf", [(t, m, None)])
    assert [x["value_as_given"] for x in d.meas_list("YuV-16S/ 63")] == ["–24.46"]
    assert [x["value_as_given"] for x in d.meas_list("YuV-16S/ 68")] == ["–23.69"]
    p = d.positions("YuV-16S/ 69")
    assert len(p) == 1 and (p[0]["axis"], p[0]["value"]) == ("elevation_asl", 5.0), p


def test_section_titles_are_features():
    """Morozova 2007 Tab. 8.1 (literature_530): 'Rim', 'Centre', 'Flood-plain' rows; samples of equal depth were merged (R2-21)."""
    head = ["Depth [cm]", "H2O content [%]", "Corg [%]", "N [%]", "Clay", "Grain Size Fraction [%] Silt", "Sand"]
    rows = [["Rim", "", "", "", "", "", ""], ["0-6", "26.2", "3.0", "0.2", "2.4", "10.6", "87.0"], ["6-11", "15.7", "2.1", "0.1", "2.3", "9.1", "88.5"],
            ["Centre", "", "", "", "", "", ""], ["0-5", "85.7", "15.5", "0.7", "2.4", "18.6", "79.0"], ["5-10", "80.0", "14.0", "0.6", "2.0", "20.0", "78.0"],
            ["Flood-plain", "", "", "", "", "", ""], ["0-5", "30.1", "3.1", "0.4", "11.1", "64.8", "24.2"], ["5-12", "28.0", "2.0", "0.3", "10.0", "60.0", "30.0"]]
    t = table("p107t1", 107, [head] + rows, caption="Tab. 8.1 Selected soil properties of a polygon rim, a polygon centre and a flood- plain soil")
    m = mapping([1], [col(3, "Corg [%]", "total_organic_carbon", "%"), col(4, "N [%]", "total_nitrogen", "%")], depth={"value_col": 1, "unit": "cm"},
                feature_kind="pit")
    d = Doc("bzpm:0562", [(t, m, None)])
    feats = sorted({f["label_as_given"] for f in d.rows("sampling_feature")})
    assert feats == ["Centre", "Flood-plain", "Rim"], feats
    assert len(d.rows("sample")) == 6
    toc = sorted(x["value_as_given"] for x in d.rows("measurement") if x["variable_code"] == "total_organic_carbon")
    assert toc == ["14.0", "15.5", "2.0", "2.1", "3.0", "3.1"], toc


def test_attribute_feature_columns_and_bare_numbers():
    """Wolter 2017 Table 4.1 (literature_548): 'Sample pre- treatment' is no feature (R2-93). Campbell-Heaton 2020 (literature_582/638):
    'IW position' is no feature, and a bare '1' never takes the place '1' of another table (Mokka Fjord wedge 1, 52 km off); the wedge
    ice is MAT_ICE (R2-47)."""
    head = ["Lab No.", "Depth level [cm below surface]", "Age [14C yrs BP]", "Sample pre- treatment"]
    t = table("p76t1", 76, [head, ["COL2643.1.1", "128–130", "3467 ± 37", "A"], ["COL2644.1.1", "140–142", "3600 ± 40", "AAA"],
                            ["COL2645.1.1", "150–152", "3800 ± 40", "A"]])
    m = mapping([1], [col(3, "Age [14C yrs BP]", "radiocarbon_age", "14C yrs BP")], id_col=1, feature_col=4, depth={"value_col": 2, "unit": "cm"})
    d = Doc("lit:LIT-0e3a064cb5", [(t, m, None)])
    assert len({f["sf_id"] for f in d.rows("sampling_feature")}) == 1
    assert not any(f["label_as_given"] in ("A", "AAA") for f in d.rows("sampling_feature"))
    sites = table("p89t1", 89, [["Wedge #", "Latitude", "Longitude"], ["1", "79.522892", "-86.806889"], ["2", "79.5230", "-86.8070"],
                                ["3", "79.5240", "-86.8080"]])
    msite = mapping([1], [], id_col=1, ttype="site_coordinates", lat_col=2, lon_col=3)
    head = ["Sample Name", "δ2H (‰)", "δ18O (‰)", "IW position (Top - 1; Middle - 2; Bottom -3)"]
    t2 = table("p95t1", 95, [head, ["EU18-W1-8", "-178.9", "-21.6", "1"], ["EU18-W1-14", "-223.1", "-28.3", "1"], ["EU18-W1-20", "-200.1", "-25.3", "2"]])
    m2 = mapping([1], [col(2, "δ2H (‰)", "d2h_water", "‰"), col(3, "δ18O (‰)", "d18o_water", "‰")], id_col=1, feature_col=4, feature_kind="ice_body")
    d2 = Doc("lit:LIT-9af41b01e9", [(sites, msite, None), (t2, m2, None)])
    assert not any(abs(f["lat"] - 79.522892) < 1e-6 for f in d2.rows("sampling_feature")), d2.rows("sampling_feature")
    assert all(s["material_type_code"] == "MAT_ICE" for s in d2.rows("sample")), [s["material_type_code"] for s in d2.rows("sample")]


def test_distance_column_is_not_a_depth_bottom():
    """Vasil'chuk 2019 Kotelny 15-M (literature_556/610): 'Depth, m' + 'Distance from left margin' were read as 0.57-2.1 m (R2-82)."""
    head = ["Sample ID", "Depth, m Distance", "from left", "mar- δ18О, ‰", "δ2Н, ‰"]
    t = table("p6t1", 6, [head, ["15-M-11", "0.57", "2.1", "–22.69", "–169.6"], ["15-M-05", "0.57", "0.9", "–22.80", "–171.4"],
                          ["15-M-02", "0.57", "0.3", "–22.10", "–170.0"]])
    m = mapping([1], [col(4, "mar- δ18О, ‰", "d18o_water", "‰"), col(5, "δ2Н, ‰", "d2h_water", "‰")], id_col=1,
                depth={"top_col": 2, "bottom_col": 3, "unit": "m"}, feature_kind="ice_body", material="MAT_ICE")
    d = Doc("lit:LIT-98ed6902d0", [(t, m, None)], lang="en")
    for lab in ("15-M-11", "15-M-05", "15-M-02"):
        p = d.positions(lab)
        assert len(p) == 1 and (p[0]["value"], p[0]["top"], p[0]["bottom"]) == (0.57, None, None), p


def test_review_pattern_names_the_place():
    """Morgenstern 2012 Table 3-1 (literature_510): review line 142 lists 'LC-1-*; LC-2-*; LC-3-*; OC-A-*; OC-B *'; OC-A-12 was filed under LC-1."""
    v = {"split_needed": "yes: ...", "site_label_as_given": "LC-1-*; LC-2-*; LC-3-*; OC-A-*; OC-B *"}
    rp = L.DocBuilder.review_pattern
    assert rp(v, "OC-A-12") == "OC-A-*" and rp(v, "LC-2-15") == "LC-2-*" and rp(v, "OC-B-3") == "OC-B *" and rp(v, "K2-5") is None
    d = Doc("lit:LIT-0aa1cc410e", [])
    rv = dict(v, review_line=142, basis="document_text", proposed_lat="72.316667", proposed_lon="126.2", proposed_unc_m="1000", note="", evidence="",
              page="54", site_name_as_stored="Kurungnakh Island")
    assert d.db.apply_review(rv, None, "", pattern="OC-A-*")["site_name"] == "OC-A"


# ---------------------------------------------------------------------------------------------------------------
# 5. water and gas rows
# ---------------------------------------------------------------------------------------------------------------
def test_surface_water_and_thermistor_tables():
    """0802 Tab. A3.5-3 (literature_516): 'downstream lake' sonde readings are reference water, not melt water (R2-61). GSC OF8492
    (literature_568/600): a table of depths and temperatures only is a thermistor profile, tagged out of scope (R2-34)."""
    head = ["Date", "Pit name", "Category", "Sample depth", "spConductivity µS/cm", "pH", "Temp °C"]
    t = table("p222t1", 222, [head, ["8/25/2024", "Tuk L-09", "downstream lake", "surface", "166.3", "7.62", "10.83"],
                              ["8/25/2024", "Tuk P-01", "borrow pit ponds", "surface", "200.1", "7.80", "11.0"],
                              ["8/26/2024", "Tuk S-02", "camp sump ponds", "surface", "250.0", "7.10", "12.0"]], caption="Tab. A3.5-3: YSI Exo2 measurements")
    m = mapping([1], [col(5, "spConductivity µS/cm", "electrical_conductivity_water", "µS/cm"), col(6, "pH", "ph_water", "pH"),
                      col(7, "Temp °C", "sample_temperature", "°C")], id_col=2, material="MAT_WATER_MELT", feature_kind="pit")
    d = Doc("bzpm:0802", [(t, m, None)])
    s = d.sample("Tuk L-09")
    assert s["material_type_code"] == "MAT_WATER_REF" and "[scope:out:water" in (s["note"] or ""), s
    t2 = table("p110t1", 110, [["Depth (m)", "Temp (°C)"], ["1", "0.30"], ["1.5", "0.42"], ["2", "0.50"], ["3", "0.61"]])
    d2 = Doc("gsc:of8492", [(t2, mapping([1], [col(2, "Temp (°C)", "sample_temperature", "°C")], depth={"value_col": 1, "unit": "m"}), None)])
    assert d2.rows("sample") and all("[scope:out:other: a table of depths and ground temperatures only" in s["note"] for s in d2.rows("sample"))


def test_ditto_marks_resolve_material():
    """GSC 85-11 Table 2.3 (literature_598/607): the material column uses ditto marks (OCR 'n'); the rows are ice, not the default sediment (R2-17)."""
    head = ["SAMPLE NUMBER", "DEPTH (CM)", "TYPE OF MATERIAL", "δ 180 (0/oo SMOW)"]
    t = table("p27t1", 27, [head, ["19", "380-390", "ice", "-27.9"], ["20", "390-400", "n", "-29.1"], ["21", "400-410", "\"", "-28.4"],
                            ["22", "410-420", "\"", "-28.0"]], caption="Table 2.3 Isotope data for Sabine Point site")
    m = mapping([1], [col(4, "δ 180 (0/oo SMOW)", "d18o_water", "0/oo SMOW")], id_col=1, depth={"value_col": 2, "unit": "cm"}, feature_kind="exposure")
    d = Doc("gsc:p85-11", [(t, m, None)])
    assert {s["label"]: s["material_type_code"] for s in d.rows("sample")} == {"19": "MAT_ICE", "20": "MAT_ICE", "21": "MAT_ICE", "22": "MAT_ICE"}


# ---------------------------------------------------------------------------------------------------------------
# the overrides' quotes are in the PDFs (only where the PDFs and pymupdf are at hand)
# ---------------------------------------------------------------------------------------------------------------
def test_override_quotes_in_pdfs():
    try:
        import pymupdf
    except ImportError:
        print("SKIP test_override_quotes_in_pdfs: no pymupdf")
        return
    pdf = ROOT / "outgoing" / "audit" / "agentic" / "pdf_r2"
    want = [("LIT-a3c17d4fba.pdf", 32, L.MAPPING_OVERRIDES[f"{PUMPLE}|*"]["label_depth"]["quote"]),
            ("LIT-2ea7a200c9.pdf", 346, L.MAPPING_OVERRIDES["lit:LIT-2ea7a200c9|*"]["depth_unit"]["quote"]),
            ("LIT-27e92217ff.pdf", 10, L.MAPPING_OVERRIDES["lit:LIT-27e92217ff|p10t1"]["positions"][0]["quote"]),
            ("LIT-c719af30ec.pdf", 51, L.MAPPING_OVERRIDES["lit:LIT-c719af30ec|p52t1"]["unit_cols"]["7"]["quote"])]
    for name, page, quote in want:
        if not (pdf / name).exists():
            print(f"SKIP quote check {name}: PDF not here")
            continue
        pages = [p.get_text() for p in pymupdf.open(str(pdf / name))]
        ok, pg = LL.TextIndex(pages).has_quote(quote, page)
        assert ok, (name, page, quote)
    a, b = (pdf / "LIT-a3c17d4fba.pdf"), (pdf / "LIT-9b8585af68.pdf")
    if a.exists() and b.exists():
        assert hashlib.md5(a.read_bytes()).hexdigest() == hashlib.md5(b.read_bytes()).hexdigest()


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
