""" (source-complete review, 2026-10-27) Writes hpc/literature_load_rules.csv, the person-kept load rules of the source-complete review (read by
extract_tables_load.py override_for). Edit the rules here and rerun:  python hpc/audit/sc_make_literature_load_rules.py hpc/literature_load_rules.csv"""
import csv
import json
import sys

R = []


def add(doc, table, field, value, why):
    R.append({"doc": doc, "table": table, "field": field, "value": json.dumps(value, ensure_ascii=False), "why": why})


PI_G = "PI decision G 2026-10-27: lake-bed and lagoon layers at the top of talik cores are out"
# ---- scope
add("10.5194/bg-2020-439", "*", "label_scope",
    {"^9728[78]$": "lake: Unit C lake-bed mud at 1 cm below the core top of E3 / U2 (Meisel 2020 p7-8, 'homogenous lake sediment'); " + PI_G},
    "SC literature_055")
add("10.2312/bzpm_0725_2018", "*", "label_scope",
    {r"^PG\s*2410-0(?:5(?:-[1-6])?|7)$|^PG\s*2411-0(?:1|2-[12])$":
        "marine: lagoon facies at the top of the talik core (BzPM 0725 p138-139, p247, p260: 'lagoon sediment with shells', salty); " + PI_G,
     r"^PG\s*2412-1(?:-[1-4])?$": "lake: lake-bottom facies at the top of the talik core (BzPM 0725 p138-139, p269: 'lake bottom ... at 510 cm'); " + PI_G},
    "SC literature_007 (16 samples)")
add("10.1007/s13753-023-00503-z", "p9t*", "scope",
    "other: model-parameter table (Niu 2023 Table 2: layer parameters of the numerical model), not sample measurements; PI decision H 2026-10-27",
    "SC literature_051")
add("crrel:sr90-1", "p157t*", "scope",
    "other: soils compacted in the laboratory for barrier covers (Fort Edwards NY; UMTRA caps, western US; CRREL SR 90-1 p153), not permafrost ground; "
    "PI decision H 2026-10-27", "SC literature_052")
add("crrel:sr90-1", "p155t*", "scope",
    "other: laboratory soils with their Proctor compaction optima (CRREL SR 90-1 p153-155), not permafrost ground; PI decision H 2026-10-27",
    "SC literature_052")
add("crrel:sr90-1", "*", "column_vars",
    [{"head": "(?i)optimum|proctor", "variable": None,
      "why": "Proctor compaction-test optimum (a soil index), not a measurement of the sample; PI decision H 2026-10-27"}], "SC literature_052")
add("10.5194/tc-11-1879-2017", "*", "label_scope",
    {r"^TS-[89]G": "other: live grass (vegetation samples TS-8G, TS-9G; Vonk 2017 p3 section 2.1, Table 1 'Vegetation'), not ground"},
    "SC literature_021")
add("lit:LIT-d672c5a673", "*", "label_scope",
    {r"^Kol-0[1-7]": "water: thermokarst-lake and polygon-pond water (Strauss 2010 Appendix 4 p119 water type; p28 'ten periglacial lake and two river "
                     "water samples')"}, "SC literature_015")
add("lit:LIT-0e3a064cb5", "*", "label_scope",
    {r"^PG\s*2108\b": "lake: PG 2108 is a sediment core of an existing lake (Wolter 2017 p50-51 'The studied lake (coring site 69.32823 N, 139.02766 W)')"},
    "SC literature_031")
add("10.7202/011312ar", "*", "sc_row_scope",
    [{"rx": r"\bUSI\s*8\b", "scope": "other: USI 8 is a non-permafrost hummock (Oksanen 2005 p178, p183)"}], "SC literature_044")
add("10.2312/bzpm_0550_2007", "p238t*", "sc_row_scope",
    [{"rx": r"(?:^|\|\s*)(?:RW|SW)(?:\s*\||$)", "scope": "water: rain water (RW) or surface water (SW) of BzPM 0550 Appendix 5-3 p238 'type'"}],
    "SC literature_003 (12 samples)")
add("10.20381/ruor-3084", "p88t*", "scope",
    "other: ground-temperature monitoring readings at thermistor depths (Duguay 2013 Table 4.2 p88, 1979-81), not samples",
    "SC literature_011 (5 pseudo-samples)")
# ---- duplicates of data publications
for doc, src, why in (("10.1134/s1028334x19070195", "src:pangaea:933094", "Vasil'chuk et al. 2021 PANGAEA 933094 = Table 2 of the paper (59 d18O)"),
                      ("10.1017/s0033822200041187", "src:pangaea:919173", "PANGAEA 919173 = the paper's data (Table 4)"),
                      ("10.21782/kz1560-7496-2019-2(13-28)", "src:pangaea:915947", "PANGAEA 915947 holds 15-M-02..19 with the same values"),
                      ("10.5194/egusphere-2026-1377", "src:pangaea:963940", "PANGAEA 963940 is the complete dataset of Table 2 (caption: Table S2)"),
                      ("lit:LIT-0aa1cc410e", "src:pangaea:848489", "PANGAEA 848489 holds K2, OC-A, OC-B and LC with the same dates"),
                      ("10.1134/s1028334x20020154", "src:pangaea:918560", "PANGAEA 918560 = Table 1 of the paper (censored ages too)")):
    add(doc, "*", "sc_link", [src], "SC duplicates: " + why)
# ---- positions
add("lit:LIT-0aa1cc410e", "*", "sc_point",
    [{"rx": r"^OC-B\b", "lat": 72.307, "lon": 126.258, "unc": 150, "name": "OC-B", "lat_as_given": "72.307", "lon_as_given": "126.258",
      "why": "OC-B as published in its data publication (PANGAEA 848489 event Lena2008_OC-B); the paper names only 'a neighboring alas to the "
             "southeast' (p52)"}], "SC literature_043")
add("10.21782/kz1560-7496-2019-2(13-28)", "*", "sc_point",
    [{"rx": "", "lat": 75.804556, "lon": 137.666556, "unc": 50, "name": "15-M", "lat_as_given": "75.804556", "lon_as_given": "137.666556",
      "why": "site 15-M as published in the data publication of this paper (PANGAEA 915947); the paper says only 'northwestern part of Kotelny "
             "Island' (p3)"}], "SC literature_034")
add("lit:LIT-7a5eb3ce1f", "*", "sc_point", [
    {"rx": r"^Buo-?04\b", "lat": 71.600, "lon": 132.227, "unc": 150, "name": "Buo-04", "lat_as_given": "N 71.600", "lon_as_given": "E 132.227",
     "why": "Buo-04 as printed in the companion paper (Schirrmeister et al., bg-2016-283 p4 section 3.1)"},
    {"rx": r"^Buo-?0[15]\b", "lat": 71.600, "lon": 132.227, "unc": 2000, "lat_as_given": "N 71.600", "lon_as_given": "E 132.227",
     "why": "Buo-01 / Buo-05 lie 1.1-1.5 km from Buo-04 along the transect of Fig. 4-1 (p64); centred on the published Buo-04 point"}],
    "SC literature_035")
add("10.2312/bzpm_0489_2004", "*", "sc_point", [
    {"rx": r"^MAK[\s-]*1$", "lat": 73.6074, "lon": 117.189, "unc": 20, "name": "Mak-1", "lat_as_given": "73.6074 N", "lon_as_given": "117.189 E",
     "why": "subprofile MAK 1 (p144) is Mak-1 of the Appendix 4-5 header p183 ('Mak-1; 73.6074 N, 117.189 E')"},
    {"rx": r"^MAK[\s-]*2$", "lat": 73.6075, "lon": 117.1824, "unc": 20, "name": "Mak-2", "lat_as_given": "73.6075 N", "lon_as_given": "117.1824 E",
     "why": "subprofile MAK-2 (p144) is Mak-2 of the Appendix 4-5 header p183 ('Mak-2; 73.6075 N, 117.1824 E')"}], "SC literature_005")
add("10.2312/bzpm_0550_2007", "p25t*", "sc_point",
    [{"rx": "", "lat": 73.632444, "lon": 117.167889, "unc": 50, "name": "C-3", "lat_as_given": "73.632444", "lon_as_given": "117.167889",
      "why": "the units of Table 10 belong to core C-3 (BzPM 0550 p19 Table 4), not to the Ebe-4 exposure of another chapter"}], "SC literature_003")
add("10.2312/bzpm_0550_2007", "*", "sc_radius",
    [{"rx": r"T\s*021", "unc": 600, "why": "T 021 printed '73.00 N, 123.830 E' (0.01 deg): about 0.6 km, not the 56 km of a whole degree"}],
    "SC literature_003")
add("10.2312/bzpm_0562_2007", "*", "sc_point",
    [{"rx": r"(?i)plain|flood", "lat": 72.366667, "lon": 126.466667, "unc": 2500, "name": "flood plain profile", "lat_as_given": "N 72°22",
      "lon_as_given": "E 126°28", "why": "the flood-plain profile lies 'in the northern part of the island' (p16): the island coordinate (p16-17), "
                                        "island-scale radius; not the polygon point"}], "SC literature_033")
add("10.7939/r30z71716", "*", "sc_place",
    [{"rx": r"^BH13(?![0-9A-Za-z])", "place": "BH13", "why": "BH13 samples (p217) belong to borehole BH13 of Table 3.1 (62.34209, -140.57761), not BH12F"}],
    "SC literature_001")
add("10.5194/cp-21-1143-2025", "*", "sc_place",
    [{"rx": r"(?i)candona|cytherissa|pisidium", "place": "Oya 5-1", "lat": 72.68, "lon": 143.53, "unc": 600, "lat_as_given": "72.68000", "lon_as_given": "143.53000",
      "why": "Table 5 (p20): all three samples (Candona, Cytherissa, Pisidium) are from profile Oya 5-1; Table A1 p31 prints Oya 5-1 at 72.68000 N, 143.53000 E (zeros padded to "
             "the table's five decimals: 0.01 deg, about 0.6 km)"}], "SC literature_050")
for doc, unc, why, n in (
        ("10.7202/011312ar", 4000, "'approximately 65 45 N and 57 30 E', a study area of about 12 km2, sites along a ca. 6 km transect (Oksanen 2005 p170, Fig. 3)", "044"),
        ("10.1017/qua.2016.15", 1000, "one coordinate for the whole Batagay megaslump, up to 800 m wide; sites 1 and 2 are different places in it (Murton 2017 p3-4)", "054"),
        ("10.1017/qua.2021.27", 1000, "one slump-centre coordinate; the slump is 1.8 km long, the headwall sections up to 0.9 km from it (Murton 2021 p3)", "020"),
        ("10.1017/qua.2018.65", 400, "the coordinate is Two Moose Lake; the slump is on its SW shore, 200-300 m from the lake centre (Grinter 2018 p2, Fig. 1C)", "040"),
        ("10.20381/ruor-20145", 400, "the coordinate is Two Moose Lake (study area); the slump is on its western shore (Grinter 2017 p33, p37)", "018"),
        ("10.2312/bzpm_0653_2012", 1100, "the report gives two positions 1.06 km apart for the Yedoma exposure (text p78 vs Tab. A1-1 p124)", "053"),
        ("10.1017/s0033822200041199", 70000, "the printed 69 N 158 E is truncated: the outcrop is at about 68.63 N 159.1 E, 62 km away", "017")):
    add(doc, "*", "sc_radius", [{"rx": "", "unc": unc, "why": why}], f"SC literature_{n}")
# ---- units and bases stated in the methods
add("10.57738/bzpm_0805_2026", "*", "column_vars",
    [{"head": r"(?i)ice\s*content", "variable": "ice_content_gravimetric_wet",
      "why": "Opel 2026 p10 section 2.4: 'we calculated the absolute ice content (mass of water / mass of wet sample x 100)': wet-mass basis"}],
    "SC literature_016")
add("10.1007/s10533-024-01132-4", "*", "column_vars",
    [{"head": r"^\s*BD\b", "variable": "dry_bulk_density",
      "why": "Liebmann 2024 methods: cylinders 'weighted field fresh, and a 2nd time after 3 days of oven-drying at 65 C': BD is dry bulk density"}],
    "SC literature_029")
add("10.1080/17518369.2017.1305157", "*", "derived_cols",
    [{"head": r"(?i)\bOC\s+content", "variable": "organic_carbon_from_loi",
      "why": "Heslop 2017 p3 Methods: OC = 50 % of the organic matter by loss on ignition (400 C, 4 h; Pribyl 2010 factor), not a measured TOC"}],
    "SC literature_039")
add("10.2312/bzpm_0653_2012", "*", "sc_unit_head",
    [{"head": r"^\s*EC\s*$", "unit": "µS/cm",
      "why": "BzPM 0653 Appendix 7 p151 prints 'EC (µS/cm)' for the same samples; p79 'EC values of 588 to 998 µS/cm'"}], "SC literature_053")

with open(sys.argv[1], "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["doc", "table", "field", "value", "why"])
    w.writeheader()
    w.writerow({"doc": "#doc_id or DOI", "table": "table_id glob or *",
                "field": "override field (extract_tables_load.py SC_FIELDS or an extract_mapping_overrides.json field)", "value": "JSON",
                "why": "(SC 2026-10-27) person-kept load rules of the source-complete review; read by extract_tables_load.py override_for"})
    w.writerows(R)
print(len(R))
