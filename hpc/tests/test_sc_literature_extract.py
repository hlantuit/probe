"""Offline tests of the extraction repairs of the source-complete review (source-complete review, 2026-10-27, L1-L9.md): the table
finder (hpc/extract_tables_find.py: continuation pages, tables split by internal rules, bodies below a header rule, data rows above a grid, a data row
inside a spanning title cell, transposed tables, spaced caption labels) and the builder DocBuilderSC (hpc/extract_tables.py: numeric first data row
never a heading, section carried over a page break, group names printed over several lines, running / laboratory number as id, the guard that lists
mapped sample tables that built nothing). Every fixture is a few cells or text lines as the review packets and the PDFs print them. No database, no
network, no model.

    python -B hpc/tests/run_all.py hpc/tests/test_sc_literature_extract.py
When the review PDFs are on the laptop (pdf_sc), the finder is also run on the pages of the findings; else those tests pass
without checking (they say so)."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hpc"))
sys.path.insert(0, str(ROOT / "hpc" / "tests"))
sys.path.insert(0, str(ROOT / "schema"))
sys.dont_write_bytecode = True
os.environ.setdefault("PSDB", str(ROOT))
os.environ.setdefault("DATA", str(ROOT))

import extract_tables as X                 # noqa: E402
import extract_tables_find as F            # noqa: E402
import extract_tables_llm as LL            # noqa: E402
from test_round5_literature import Doc, col, mapping, table, yes      # noqa: E402  (the round-5 harness)

PDF_SC = ROOT / "outgoing" / "audit" / "agentic" / "pdf_sc"


def SC(doc_id, tables, **kw):
    return Doc(doc_id, tables, builder=X.DocBuilderSC, **kw)


def line(text, top, x0=72.0, step=None, xs=None, h=8.0):
    """A text line as cluster_lines makes it, its words at the given x positions (xs) or every `step` points."""
    words = []
    for i, w in enumerate(text.split()):
        x = xs[i] if xs else x0 + i * (step or 40.0)
        words.append({"text": w, "x0": x, "x1": x + 5.5 * len(w), "top": top, "bottom": top + h, "upright": True})
    return F.cluster_lines(words)[0]


# ---------------------------------------------------------------------------------------------------------------
# finder: captions, spanning cells, data rows above a grid, split tables, transposed tables, bodies below a rule
# ---------------------------------------------------------------------------------------------------------------
def test_spaced_caption_label():
    """BzPM 0653 Appendix 6 (literature_053): 'Tab. A 6-1:' was no caption, so the table under it (and its four continuation pages) was not found."""
    m = F.CAPTION_RE.match("Tab. A 6-1: Analytical data of soil profiles")
    assert m and F.caption_label(m) == "Table A6-1", m
    assert F.caption_label(F.CAPTION_RE.match("Table 2. Values")) == "Table 2"
    assert F.caption_label(F.CAPTION_RE.match("Table A3 Dissolved organic carbon")) == "Table A3"


def test_data_row_inside_a_spanning_title_cell():
    """Vasil'chuk 2018 Akkani Table 1 (literature_023): the first sample of each block was printed in the ruled cell of the section title."""
    raw = [["Номер\nобразца", "Характеристика\nотбора проб", "δ18О, ‰", "δ2H, ‰", "dexc, ‰"],
           ["Отбор по горизонтали на глубине 0,4 м от кровли пласта на\nрасстоянии от левого края пласта 0–61,8 м\n16-М-69 0 −17,69 −134 7,52",
            None, None, None, None],
           ["16-М-70", "2,3", "−17,68", "−129,2", "12,24"]]
    title = raw[1][0]
    grid = [r if r[1] is not None else [title] * 5 for r in raw]
    out, spans = F.split_spanning_data_rows(raw, grid, [(1, 1), (1, 2), (1, 3), (1, 4)])
    assert len(out) == 4, out
    assert out[2] == ["16-М-69", "0", "−17,69", "−134", "7,52"], out[2]
    assert out[1][0].startswith("Отбор по горизонтали") and "16-М-69" not in out[1][0]
    assert out[3][0] == "16-М-70" and sorted(spans) == [(1, 1), (1, 2), (1, 3), (1, 4)], spans


def test_data_rows_above_a_grid_are_rows():
    """Tam 2009 p66 'E10' (literature_014) and Duguay 2013 p354 '78-A-62 4.9 5 10-20 Vr-Vx' (literature_011): the first row of a continuation
    page sat above the ruled area; it went to the preamble and was read as the heading."""
    t = {"cells": [["E2", "10.2", "6.84"], ["E2a", "56.1", "5.47"], ["E6", "5.6", "5.79"]], "merged": []}
    left = F.recover_data_rows(t, [line("E10 94.2 6.06", 80)])
    assert left == [] and t["cells"][0] == ["E10", "94.2", "6.06"] and t["rows_from_above"] == 1, t
    t = {"cells": [["78-A-62", "5.5", "5.6", "10-20", "Vr-Vx"], ["78-A-62", "6.4", "6.5", "5-10", "Vr-Vx"], ["78-A-51", "0.3", "0.6", "15-25", "Vx"]],
         "merged": [], "col_x": [[72, 120], [160, 180], [220, 240], [280, 310], [350, 420]]}
    head = line("BOREHOLE TOP BOTTOM % ICE Ground Ice Description", 80, xs=[72, 160, 220, 280, 292, 350, 390, 410])
    data = line("78-A-62 4.9 5 10-20 Vr-Vx", 92, xs=[72, 160, 220, 280, 350])
    left = F.recover_data_rows(t, [head, data])
    assert [L["text"] for L in left] == [head["text"]], left               # the heading line stays in the preamble
    assert t["cells"][0] == ["78-A-62", "4.9", "5", "10-20", "Vr-Vx"], t["cells"][0]


def test_heading_line_is_not_taken_for_a_data_row():
    t = {"cells": [["B1", "31.9", "7.09"], ["B2", "63.2", "6.90"], ["B3", "93.9", "6.02"]], "merged": []}
    assert len(F.recover_data_rows(t, [line("SID θm(%) pH", 60)])) == 1 and len(t["cells"]) == 3


def test_blocks_cut_by_internal_rules_are_one_table():
    """Duguay 2013 Table K5 p354 (literature_011): internal rules cut the page into five tables; the four without a heading were lost
    (78-A-40, 78-A-51 below 3.4 m)."""
    def tb(top, bottom, rows):
        return {"kind": "pdf_rules", "bbox": [72.0, top, 493.0, bottom], "cells": rows, "merged": [], "caption": "", "label": None, "notes": ""}
    a = tb(104, 289, [["78-A-62", "4.9", "5", "10-20", "Vr-Vx"], ["78-A-51", "3.2", "3.4", "1-5", "Vx-Vs"]])
    b = tb(290, 475, [["78-A-51", "3.8", "4", "1-5", "Vx-Vs"], ["78-A-40", "1.1", "1.35", "3", "Vs"]])
    c = tb(476, 568, [["78-A-40", "1.35", "1.8", "15", "Vs"]])
    out = F.merge_split_tables([a, b, c])
    assert len(out) == 1 and len(out[0]["cells"]) == 5 and out[0]["joined_blocks"] == 3 and out[0]["bbox"][3] == 568, out
    h = tb(600, 700, [["BOREHOLE", "TOP", "BOTTOM", "% ICE", "Ground Ice Description"], ["78-A-8", "0.2", "0.6", "20-95", "Vs"]])
    assert len(F.merge_split_tables([tb(104, 590, a["cells"]), h])) == 2          # a table with its own heading is another table


def test_transposed_table():
    """Schirrmeister 2025 Table 1 (literature_050): the IRSL samples are printed in columns; the three ages were never loaded."""
    t = {"cells": [["Sample ID", "", "L14-12-OSL3", "L14-12-OSL1", "L14-12-OSL1"],
                   ["(grain-size fraction)", "", "(63–90µm)", "(63–90µm)", "(40–63µm)"],
                   ["n", "", "25", "20", "20"], ["Mean", "(Gy)", "295.1±1.2", "287.5±2.7", "271.9±0.6"],
                   ["Water content", "(%)", "35±5", "35±5", "35±5"], ["Age", "(ka)", "117.6±6.0", "127.3±6.1", "117.8±6.8"]], "merged": [], "notes": ""}
    assert F.transpose_sample_columns(t) and t["transposed"]
    assert t["cells"][0][:4] == ["Sample ID", "(grain-size fraction)", "n", "Mean"] and t["cells"][1][3] == "(Gy)", t["cells"][:2]
    assert t["cells"][2] == ["L14-12-OSL3", "(63–90µm)", "25", "295.1±1.2", "35±5", "117.6±6.0"], t["cells"][2]
    a6 = {"cells": [["Sample", "LOI105", "LOI550", "LOI950"], ["RS1-16-1", "0.43", "0.39", "0.40"], ["RS1-16-2", "0.29", "0.27", "0.28"],
                    ["RS1-16-3", "0.37", "0.35", "0.35"], ["RS1-16-4", "0.31", "0.30", "0.29"]], "merged": []}
    assert not F.transpose_sample_columns(a6) and "transposed" not in a6     # samples in rows (Frappier Table A6): untouched


def test_body_below_the_header_rule():
    """Strauss 2010 Appendix 1 p110-114 (literature_015, ~2100 values) and Frappier 2017 Table A6 (literature_009): the rules close the heading
    block only; the body under it was not read. Strauss p117: the parser stopped at a rule between groups of rows."""
    data = [line("DY-01-A-01 43.45 46 12 57", 139 + 13 * i, xs=[72, 160, 220, 280, 340]) for i in range(4)]
    text = [line("These are the results of the analyses.", 300)]
    got = F.lines_below_rule(data + text, 134.0, 67.0, 743.0, 595.0)
    assert len(got) == 4, [L["text"] for L in got]
    assert F.lines_below_rule(text, 290.0, 67.0, 743.0, 595.0) == []             # running text under a table is not its body
    far = [line("DY-01-A-01 43.45 46 12 57", 170, xs=[72, 160, 220, 280, 340])]
    assert F.lines_below_rule(far, 134.0, 67.0, 743.0, 595.0) == []              # a gap under the rule: the table ended there


def test_template_row_keeps_every_word():
    col_x = [[77, 150], [160, 200], [230, 270], [300, 330]]
    L = line("RS2-16-MI-44 Unit 3 3.03 0.06", 80, xs=[77, 160, 185, 232, 302])
    assert F.template_row(L["words"], col_x) == ["RS2-16-MI-44", "Unit 3", "3.03", "0.06"]


def test_template_continuation_is_linked():
    """Frappier 2017 p90 (literature_009): a page read in the columns of the table before it continues that table."""
    a = {"table_id": "p89t1", "page": 89, "index": 1, "cells": [["Sample ID", "Ca"], ["RS2-16-MI-43", "3.92"]], "caption": "Table A1", "label": "Table A1",
         "continued": False, "bbox": [77, 114, 540, 744], "page_h": 792}
    b = {"table_id": "p90t1", "page": 90, "index": 1, "cells": [["Unit 3 header", "x"], ["RS2-16-MI-44", "3.03"]], "caption": "", "label": None,
         "continued": False, "bbox": [77, 300, 540, 500], "page_h": 792, "template_of": "p89t1"}
    F.link_continuations([a, b])
    assert b["continues"] == "p89t1"


def _pdf(name):
    p = PDF_SC / name
    if not p.exists():
        print(f"   (skipped: {p} not on this machine)")
        return None
    return p


def test_pdf_frappier_continuation_pages():
    """Frappier 2017 (literature_009): p90, p92 and p104 continue Tables A1, A2, A5 (189 values); Table A6 p105 has its body (100 values)."""
    p = _pdf("LIT-26bd431939.pdf")
    if p is None:
        return
    ts, info = F.pdf_tables(str(p), [], pages_only=[89, 90, 103, 104, 105])
    by = {t["table_id"]: t for t in ts}
    assert by["p90t1"]["continues"] == "p89t1" and by["p90t1"]["cells"][0][:3] == ["RS2-16-MI-44", "Unit 3", "3.03"], by["p90t1"]["cells"][0]
    assert len(by["p90t1"]["cells"]) == 18 and len(by["p90t1"]["cells"][0]) == len(by["p89t1"]["cells"][0])
    assert by["p104t1"]["continues"] == "p103t1" and len(by["p104t1"]["cells"]) == 23
    a6 = by["p105t1"]
    assert len(a6["cells"]) >= 30 and any(r[0] == "RS1-16-1" for r in a6["cells"]), len(a6["cells"])


def test_pdf_strauss_appendix_bodies():
    """Strauss 2010 (literature_015): Appendix 1 p110 has its 34 sample rows; Appendix 3 p117 is read in the columns of p116 and continues it."""
    p = _pdf("LIT-d672c5a673.pdf")
    if p is None:
        return
    ts, info = F.pdf_tables(str(p), [], pages_only=[110, 116, 117])
    by = {t["table_id"]: t for t in ts}
    assert sum(1 for r in by["p110t1"]["cells"] if r[0].startswith("DY-")) >= 30
    p117 = by["p117t1"]
    assert p117["continues"] == "p116t1" and len(p117["cells"][0]) == len(by["p116t1"]["cells"][0])
    row = next(r for r in p117["cells"] if r[0] == "DY-04-A-05")
    assert row[3] == "6.9" and row[6] == "19.0", row                           # altitude and the mean d18O in their own columns
    assert sum(1 for r in p117["cells"] if r[0].startswith("DY-")) == 43        # the rows below the rule at 398 pt too


def test_pdf_bzpm0653_appendix6():
    """BzPM 0653 Appendix 6 (literature_053, ~1300 values): Tab. A 6-1 and its continuation pages are found."""
    p = _pdf("0653.pdf")
    if p is None:
        return
    ts, info = F.pdf_tables(str(p), [], pages_only=[144, 145, 146])
    by = {t["table_id"]: t for t in ts}
    assert by["p144t1"]["label"] == "Table A6-1" and by["p145t1"]["continues"] == "p144t1" and by["p146t1"]["continues"] == "p144t1"
    assert by["p145t1"]["header_rows_hint"] == 1 and by["p145t1"]["cells"][1][:2] == ["KYTF 3.1. Oe/Oa", "35"], by["p145t1"]["cells"][1]


def test_pdf_murton_first_row_after_the_page_break():
    """Murton 2021 Table 5 p11 (literature_020): 18-B-VV/150, printed above the page's first rule, was lost."""
    p = _pdf("LIT-27e92217ff.pdf")
    if p is None:
        return
    ts, info = F.pdf_tables(str(p), [], pages_only=[10, 11])
    t = next(t for t in ts if t["table_id"] == "p11t1")
    assert t["cells"][0][0] == "18-B-VV/150" and t["continues"] == "p10t1" and t["rows_from_above"] == 1, t["cells"][:2]


# ---------------------------------------------------------------------------------------------------------------
# builder: headings, sections, group names, ids, the guard
# ---------------------------------------------------------------------------------------------------------------
PUMPLE_218 = [["Site", "Epoch", "Sample", "Depth (cm)", "δ H (‰)", "δ 18O (‰)", "d‐excess (‰)"],
              ["BH17", "Holocene", "BH17‐70 (30‐40)", "30‐40", "‐169.74", "‐21.46", "1.98"],
              ["BH17", "Holocene", "BH17‐166‐155‐166", "155‐166", "‐180.21", "‐22.41", "‐0.93"],
              ["BH17", "Holocene", "BH17‐232‐202‐212", "202‐212", "‐182.22", "‐22.88", "0.79"],
              ["BH17", "Holocene", "BH17‐256‐246‐256", "246‐256", "‐176.90", "‐22.38", "2.11"]]


def pumple_doc(builder=X.DocBuilderSC):
    t = table("p218t3", 218, PUMPLE_218)
    m = mapping([1, 2], [col(5, "δ H (‰) ‐169.74", "d2h_water", "‰"), col(6, "δ 18O (‰) ‐21.46", "d18o_water", "‰"),
                         col(7, "d‐excess (‰) 1.98", "d_excess", "‰")], id_col=3, feature_col=1,
                depth={"top_col": None, "bottom_col": None, "value_col": 4, "unit": "cm", "axis": "depth_below_surface"})
    return Doc("lit:LIT-sctest218", [(t, m, yes(5, 6, 7))], builder=builder)


def test_numeric_first_data_row_is_not_a_heading():
    """Pumple 2016 p218 (literature_001): the first data row BH17-70 was read as a second heading row (polluted headings, sample lost);
    BzPM 0550 Appendix 5-3 'pH 5,78' / 'Conductivity 25' (literature_003)."""
    assert "BH17‐70 (30‐40)" not in pumple_doc(X.DocBuilderR5).labels()            # the fault
    d = pumple_doc()
    assert "BH17‐70 (30‐40)" in d.labels(), d.labels()
    assert d.meas("BH17‐70 (30‐40)")["d_excess"]["value_num"] == 1.98
    assert d.ctx.mappings_corrected["numeric first data row read as a heading row: given back to the data (SC)"] == 1
    t = table("p238t1", 238, [["Nr", "Sample", "date", "pH", "Conductivity"], ["1", "LD05-99/01", "12.08.2005", "5,78", "25"],
                              ["2", "LD05-IW-1.30", "14.08.2005", "6,37", "50,8"], ["3", "LD05-IW-4.1", "15.08.2005", "6,76", "65,3"],
                              ["5", "LD05-IW-4.3", "15.08.2005", "7,69", "68,6"]])
    db = X.DocBuilderSC.__new__(X.DocBuilderSC)
    db.meta = {"language": "en"}
    hr, back = db.sce_header_rows(t, mapping([1, 2], [col(4, "pH 5,78", "ph_water"), col(5, "Conductivity 25", "electrical_conductivity_water")], id_col=1))
    assert hr == [1] and back == [2], (hr, back)


def test_sieve_heading_row_stays_a_heading():
    t = table("p202t1", 202, [["Sample", "Sieve", "Sieve", "Sieve"], ["", "2000", "1000", "500"], ["BH11-100", "2.1", "5.3", "12.0"],
                              ["BH11-120", "1.0", "4.4", "10.2"], ["BH11-140", "0.5", "3.9", "9.8"]])
    db = X.DocBuilderSC.__new__(X.DocBuilderSC)
    db.meta = {"language": "en"}
    m = mapping([1, 2], [col(c, "Sieve", "grain_size_class_fraction", "%") for c in (2, 3, 4)], id_col=1)
    assert db.sce_header_rows(t, m) == ([1, 2], [])


MURTON_10 = [["Sample ID", "Depth", "Lab ID", "14C age"], ["", "(m)", "", "(14C yr BP)"], ["Upper ice complex", "", "", ""],
             ["18-B-VV/1", "17.0", "IGANAMS-6573", "45,235 ± 370"], ["18-B-VV/5", "16.0", "IGANAMS-6575", "44,100 ± 350"]]
MURTON_11 = [["18-B-VV/150", "15.0", "IGANAMS-6590", "46,000 ± 400"], ["18-B-VV/15", "14.8", "IGANAMS-6574", "46,785 ± 470"],
             ["Woody debris above lower sand", "", "", ""], ["21.6/B/3/2", "18.5", "Poz-66024", ">49,000"]]


def test_section_carried_over_the_page_break():
    """Murton 2021 Table 5 (literature_020): the rows of p11 above its first section heading lost 'Upper ice complex' (generic feature)."""
    t1 = table("p10t1", 10, MURTON_10, label="Table 5", caption="Table 5. Radiocarbon ages")
    t2 = table("p11t1", 11, MURTON_11, continues="p10t1")
    m = mapping([1, 2], [col(4, "14C age (14C yr BP)", "radiocarbon_age", "14C yr BP")], id_col=1,
                depth={"top_col": None, "bottom_col": None, "value_col": 2, "unit": "m", "axis": "depth_below_surface"})

    def feat(d, lab):
        sf = {f["sf_id"]: f for f in d.rows("sampling_feature")}[d.sample(lab)["sf_id"]]
        return sf.get("label") or sf.get("label_as_given")
    r5 = Doc("lit:LIT-sctest020", [(t1, m, yes(4)), (t2, None, None)])
    d = SC("lit:LIT-sctest020", [(t1, m, yes(4)), (t2, None, None)])
    assert feat(d, "18-B-VV/150") == feat(d, "18-B-VV/1"), (feat(d, "18-B-VV/150"), feat(d, "18-B-VV/1"))
    assert feat(r5, "18-B-VV/150") != feat(r5, "18-B-VV/1")                       # the fault
    assert feat(d, "21.6/B/3/2") != feat(d, "18-B-VV/1")                           # the page's own section starts a new feature
    assert d.ctx.flags["section heading carried over the page break (SC)"] == 2


MEISEL_13 = [["Core/location", "Lab no.", "Depth [cm]", "14C age [yrBP]"], ["E3", "97287", "1", "3400"], ["Emaiksoun", "97308", "1", "1595"],
             ["Lake", "97299", "20", "1285"], ["", "97307", "33", "2355"], ["U2", "97288", "1", "2785"], ["Unnamed", "97306", "1", "775"],
             ["Lake", "97304", "20", "810"], ["", "97309", "34", "1230"]]


def test_group_name_printed_over_several_lines():
    """Meisel 2020 Table 2 (literature_055): 'E3 / Emaiksoun / Lake' filled down made the features 'Emaiksoun' and 'Lake'."""
    t = table("p13t1", 13, MEISEL_13, label="Table 2")
    m = mapping([1], [col(4, "14C age [yrBP]", "radiocarbon_age", "yrBP")], id_col=2, feature_col=1, fill_down_cols=[1],
                depth={"top_col": None, "bottom_col": None, "value_col": 3, "unit": "cm", "axis": "depth_below_surface"})
    d = SC("lit:LIT-sctest055", [(t, m, yes(4))])
    sf = {f["sf_id"]: (f.get("label") or f.get("label_as_given")) for f in d.rows("sampling_feature")}
    assert sf[d.sample("97307")["sf_id"]] == "E3 Emaiksoun Lake" == sf[d.sample("97287")["sf_id"]], sf
    assert sf[d.sample("97309")["sf_id"]] == "U2 Unnamed Lake", sf
    r5 = Doc("lit:LIT-sctest055", [(t, m, yes(4))])
    assert {f.get("label") or f.get("label_as_given") for f in r5.rows("sampling_feature")} >= {"Lake"}     # the fault


def test_wrapped_group_names_of_the_first_part_never_reach_its_continuation():
    """Rebuild 2026-10-28 (LIT-be47025d2a p61, Mahony p198, msu_3236 p265): the joined group names were kept in the mapping, which a continuation
    page inherits; their row numbers were the first part's -> IndexError in build_table and the tables were not loaded. They are now computed on
    the grid being built."""
    t1 = table("p13t1", 13, MEISEL_13, label="Table 2")
    t2 = table("p14t1", 14, [["U5", "97401", "1", "900"], ["Long", "97402", "5", "950"]], continues="p13t1")
    m = mapping([1], [col(4, "14C age [yrBP]", "radiocarbon_age", "yrBP")], id_col=2, feature_col=1, fill_down_cols=[1],
                depth={"top_col": None, "bottom_col": None, "value_col": 3, "unit": "cm", "axis": "depth_below_surface"})
    d = SC("lit:LIT-sctest055c", [(t1, m, yes(4)), (t2, None, None)])
    sf = {f["sf_id"]: (f.get("label") or f.get("label_as_given")) for f in d.rows("sampling_feature")}
    assert sf[d.sample("97402")["sf_id"]] == "U5 Long" and sf[d.sample("97307")["sf_id"]] == "E3 Emaiksoun Lake", sf
    assert not d.ctx.internal_errors and "sce_joined_groups" not in d.db.accepted["p14t1"]


def test_laboratory_number_is_not_the_sample_id():
    """Frappier 2017 Table A3 (literature_009): id 'Lab ID', feature 'Sample ID' made 35 spurious features."""
    t = table("p93t1", 93, [["Lab ID", "Sample ID", "Sample Unit", "DOC (ppm)", "δ13CDOC (‰)"], ["C-111354", "RS1-16-16+17", "RTL", "30.15", "-26.33"],
                            ["C-111355", "RS2-16-MI-1", "Unit 1", "12.10", "-27.10"], ["C-111356", "RS2-16-MI-2", "Unit 1", "11.80", "-27.40"],
                            ["C-111357", "RS2-16-MI-5", "Unit 2", "9.90", "-26.90"]])
    m = mapping([1], [col(5, "δ13CDOC (‰)", "d13c_doc", "‰")], id_col=1, feature_col=2)
    d = SC("lit:LIT-sctest009", [(t, m, yes(5))])
    assert sorted(d.labels()) == ["RS1-16-16+17", "RS2-16-MI-1", "RS2-16-MI-2", "RS2-16-MI-5"], d.labels()
    assert len(d.rows("sampling_feature")) == 3, [f.get("label") for f in d.rows("sampling_feature")]


def test_guard_lists_mapped_tables_that_built_nothing():
    """Grinter 2017 Table 7 (literature_018: mapping cut by the token limit, 92 values) and Frappier Tables A4 / A6 (literature_009: mapped
    sample data, no bundle): silent before."""
    t1 = table("p91t1", 91, [["Sample ID", "Carbon Source", "Lab ID", "14C age (yr BP)"], ["13-MG-IW1-2", "DIC", "UOC-0137", "1749"],
                             ["13-MG-IW1-3", "DOC", "UOC-0138", "1810"], ["13-MG-IW2-1", "DOC", "UOC-0139", "2100"]])
    m1 = mapping([1], [], id_col=1)
    t2 = table("p94t1", 94, [["Sample ID", "Unit", "MV (µm)"], ["RS1-16-1", "TL", "33.2"], ["RS1-16-2", "TL", "35.1"], ["RS1-16-3", "TL", "30.0"]])
    m2 = mapping([1], [col(3, "MV (µm)", "grain_size_mean", "µm")], id_col=1)
    d = SC("lit:LIT-sctestguard", [(t1, m1, None), (t2, m2, {"3": {"verdict": "no", "why": "test"}})])
    d.db.recs[LL.mapping_key("lit:LIT-sctestguard", t1)]["truncated"] = True
    fails = d.db.sce_failures({})
    why = {(f["table_id"], f["reason"]) for f in fails}
    assert ("p91t1", "mapping truncated by the token limit: re-map with --retry-truncated") in why, fails
    assert ("p94t1", "mapped as sample data, not accepted") in why, fails
    ok = SC("lit:LIT-sctestguard2", [(t2, m2, yes(3))])
    assert ok.db.sce_failures({"p94t1": (3, "")}) == [] and ok.labels()
    assert [f["reason"] for f in ok.db.sce_failures({"p94t1": (0, "not placed: no coordinates")})] == ["mapped sample table built no rows"]


def test_continuation_with_its_own_headings_is_not_the_same_columns():
    """Frappier 2017 Table A4 p94-102 (literature_009): every page prints other size classes under the same table; the first part's mapping
    must not be used for them (the map stage maps them, the builder builds them from their own mapping). A page that repeats the headings with
    other wrapping or merged-cell copies (Pumple 2016 p191) keeps the first part's mapping."""
    a = {"table_id": "p94t1", "cells": [["Sample ID", "Unit", "2000 µm", "1670 µm"], ["RS1_16_5", "TL", "0.00", "0.00"]]}
    b = {"table_id": "p95t1", "continues": "p94t1", "cells": [["Sample ID", "Unit", "418.6 µm", "352.0 µm"], ["RS1_16_5", "TL", "0.00", "0.43"]]}
    c = {"table_id": "p96t1", "continues": "p94t1", "cells": [["Sample ID", "Unit", "2000 µm", "1670 µm"], ["RS1_16_9", "TL", "0.10", "0.20"]]}
    d = {"table_id": "p97t1", "continues": "p94t1", "cells": [["RS1_16_12", "TL", "0.10", "0.20"]]}
    assert LL.continuation_has_own_headings(b, [a, b]) and not LL.continuation_has_own_headings(c, [a, c])
    assert not LL.continuation_has_own_headings(d, [a, d])
    p190 = {"table_id": "p190t1", "cells": [["Sample", "Total weight", "Ice volume"], ["Sample", "(wet) (g)", "content (%)"], ["BH11-100", "498.3", "69"]]}
    p191 = {"table_id": "p191t1", "continues": "p190t1", "cells": [["Sample", "Total", "Ice volume content"], ["Sample", "weight (wet) (g)", "(%)"],
                                                                   ["BH11-130", "398.3", "59"]]}
    assert not LL.continuation_has_own_headings(p191, [p190, p191])
    t1 = table("p94t1", 94, a["cells"] + [["RS1_16_6", "TL", "0.10", "0.00"], ["RS1_16_7", "TL", "0.20", "0.00"]])
    t2 = table("p95t1", 95, b["cells"] + [["RS1_16_6", "TL", "0.30", "0.40"], ["RS1_16_7", "TL", "0.50", "0.60"]], continues="p94t1")
    m1 = mapping([1], [col(3, "2000 µm", "grain_size_class_fraction", "%")], id_col=1)
    m2 = mapping([1], [col(3, "418.6 µm", "grain_size_class_fraction", "%")], id_col=1)
    dd = SC("lit:LIT-sctesta4", [(t1, m1, yes(3)), (t2, m2, yes(3))])
    heads = {x["variable_as_given"] for x in dd.rows("measurement")}
    assert "418.6 µm" in heads and dd.ctx.mappings_corrected["continuation page with headings of its own: its own mapping, not the first part's (SC)"] == 1, heads
    un = SC("lit:LIT-sctesta4b", [(t1, m1, yes(3)), (table("p95t1", 95, t2["cells"], continues="p94t1"), None, None)])
    assert [f["reason"] for f in un.db.sce_failures({"p94t1": (3, ""), "p95t1": (3, "")})] == [
        "continuation page with headings of its own built with the first part's mapping: run the map stage for it"]


def test_review_rows_follow_a_recovered_first_row():
    """Tam 2009 p66 (literature_014): the coordinate review names rows 1-5 of the grid as stored (E2 ... G5a); after the re-extraction E10 is row 1."""
    t = table("p66t1", 66, [["E10", "94.2", "6.06"], ["E2", "10.2", "6.84"], ["E2a", "56.1", "5.47"]])
    t["rows_from_above"] = 1
    rv = {"review_line": 7, "basis": "document_table", "proposed_lat": "55.1", "proposed_lon": "-85.1", "proposed_unc_m": "10", "current_lat": "55.0",
          "current_lon": "-85.0", "current_unc_m": "10", "site_name_as_stored": "Shores of Hudson Bay", "site_label_as_given": "E2", "split_needed": "no",
          "evidence": "Table 4", "note": "", "page": "60"}
    db = X.DocBuilderSC.__new__(X.DocBuilderSC)
    db.ctx, db.tj, db.src = type("Ctx", (), {"site_review": {("src:t", "", 66, 1, 1): rv, ("src:t", "", 66, 1, 2): rv}})(), {"part": ""}, "src:t"
    got = db.review_rows(t)
    assert got[0] is None and got[1] is rv and got[2] is rv, got


def test_build_helpers():
    built = {}
    X.sc_built(built, "p1t1", 0, "no data rows (no value in any mapped column)")
    X.sc_built(built, "p1t1", 4, "")
    assert built["p1t1"] == (4, "no data rows (no value in any mapped column)")
    X.sc_built(built, "p1t1", 0, "bundle rejected by the validator", replace=True)
    assert built["p1t1"] == (0, "bundle rejected by the validator")


if __name__ == "__main__":
    import traceback
    bad = 0
    for n, f in sorted(globals().items()):
        if n.startswith("test_") and callable(f):
            try:
                f()
                print("PASS", n)
            except Exception:
                bad += 1
                print("FAIL", n, traceback.format_exc(limit=3))
    sys.exit(1 if bad else 0)
