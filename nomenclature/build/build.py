"""Build every vocabulary / crosswalk CSV and its human-readable markdown from the data modules in build/.

    .venv/Scripts/python build/build.py

Outputs (overwritten):
  vocab/sources.csv
  vocab/material_type.csv|.md, ground_ice_genetic.csv, ground_ice_form.csv, ice_timing.csv, ice_morphology.csv
  (one md: vocab/ground_ice.md), cryostructure.csv, cryostructure_qualifiers.csv, cryogenic_soil_structure.csv
  (md: vocab/cryostructure.md), cryostrat_context.csv|.md, host_sediment.csv|.md, ice_content_quantities.csv|.md
  crosswalks/*.csv + crosswalks/crosswalks.md
The data modules are the single source of truth; edit them, not the CSVs.
"""
import csv
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import data_sources as S  # noqa: E402
import data_material as M  # noqa: E402
import data_ice as I  # noqa: E402
import data_cryostructure as C  # noqa: E402
import data_context as X  # noqa: E402
import data_sediment as SED  # noqa: E402
import data_crosswalks as XW  # noqa: E402
import data_icecontent as Q  # noqa: E402

VOC = os.path.join(ROOT, "vocab")
XWD = os.path.join(ROOT, "crosswalks")
os.makedirs(VOC, exist_ok=True)
os.makedirs(XWD, exist_ok=True)

SRC = {s["key"]: s for s in S.SOURCES}

# ---------------------------------------------------------------------------------------------------------------
_TR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k",
       "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
       "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "'", "э": "e", "ю": "yu", "я": "ya"}


def translit(s):
    """Simplified BGN/PCGN-style transliteration (lower case output)."""
    return "".join(_TR.get(ch, ch) for ch in s.lower())


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") if isinstance(r, dict) else r[i] for i, h in enumerate(header)])
    return len(rows)


def keys_in(text):
    return sorted({k for k in SRC if re.search(r"(?<![A-Z0-9_])" + re.escape(k) + r"(?![A-Z0-9_])", text or "")})


def md_escape(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        out.append("| " + " | ".join(md_escape(x) for x in r) + " |")
    return "\n".join(out)


def md_refs(used):
    lines = ["", "## Sources", ""]
    for k in sorted(used):
        s = SRC[k]
        link = f" https://doi.org/{s['doi']}" if s.get("doi") else (f" {s['url']}" if s.get("url") else "")
        status = "opened" if s["opened"] == "yes" else ("NOT OPENED - " + s["opened"])
        lines.append(f"- **{k}** ({status}): {s['ref']}{link}")
    return "\n".join(lines) + "\n"


def write_md(path, title, intro, sections, used):
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n{intro.strip()}\n")
        for h, body in sections:
            f.write(f"\n## {h}\n\n{body.strip()}\n")
        f.write(md_refs(used))


counts = {}

# ---------------------------------------------------------------------------------------------------------------
# sources
counts["sources"] = write_csv(os.path.join(VOC, "sources.csv"), ["key", "opened", "ref", "doi", "url", "local"], S.SOURCES)

# ---------------------------------------------------------------------------------------------------------------
# V0 material
hdr = ["code", "label", "broader", "definition", "source", "source_loc", "notes"]
counts["material_type"] = write_csv(os.path.join(VOC, "material_type.csv"), hdr, M.MATERIAL)
used = set()
for m in M.MATERIAL:
    used |= set(keys_in(m["source"] + " " + m["source_loc"] + " " + m["notes"]))
write_md(os.path.join(VOC, "material_type.md"), "Material type (V0)",
         """Top-level type of every physical sample (scope widened 2026-10-02: all permafrost samples). Exactly one value
per sample. Ice samples additionally take `ground_ice_genetic` / `ground_ice_form` (see ground_ice.md); sediment samples
take host-sediment and cryostructure terms; biological subsamples take MIxS terms (vocab/measurement/).
Codes are stable identifiers; labels may be translated.""",
         [("Terms", md_table(["code", "label", "definition", "source (location)", "notes"],
                             [[m["code"], m["label"], m["definition"], f"{m['source']} ({m['source_loc']})", m["notes"]] for m in M.MATERIAL]))],
         used)

# ---------------------------------------------------------------------------------------------------------------
# V1 ground ice
gen_rows = []
for g in I.GENETIC:
    cyr, tr_, gsrc = ("", "", "")
    if g["ru"]:
        parts = [p.strip() for p in g["ru"].split("|")]
        cyr = parts[0]
        tr_ = translit(cyr)
        gsrc = " | ".join(parts[2:]) if len(parts) > 2 else ""
    gen_rows.append(dict(code=g["code"], label=g["label"], broader=g["broader"], definition=g["definition"], source=g["source"],
                         source_loc=g["loc"], ru_term=cyr, ru_translit=tr_, ru_source=gsrc, notes=g["notes"]))
counts["ground_ice_genetic"] = write_csv(os.path.join(VOC, "ground_ice_genetic.csv"),
                                         ["code", "label", "broader", "definition", "source", "source_loc", "ru_term", "ru_translit", "ru_source", "notes"], gen_rows)
form_rows = [dict(code=f["code"], label=f["label"], broader=f["broader"], definition=f["definition"], size_or_threshold=f["threshold"],
                  source=f["source"], source_loc=f["loc"], notes=f["notes"]) for f in I.FORM]
counts["ground_ice_form"] = write_csv(os.path.join(VOC, "ground_ice_form.csv"),
                                      ["code", "label", "broader", "definition", "size_or_threshold", "source", "source_loc", "notes"], form_rows)
tim_rows = [dict(code=t["code"], label=t["label"], definition=t["definition"], source=t["source"], source_loc=t["loc"],
                 ru_term=(t["ru"].split("|")[0].strip() if t["ru"] else ""), ru_translit=(translit(t["ru"].split("|")[0].strip()) if t["ru"] else "")) for t in I.TIMING]
counts["ice_timing"] = write_csv(os.path.join(VOC, "ice_timing.csv"), ["code", "label", "definition", "source", "source_loc", "ru_term", "ru_translit"], tim_rows)
morph_rows = [dict(attribute=a, value=v, label=l, rule=r, source=s) for a, v, l, r, s in I.MORPH]
counts["ice_morphology"] = write_csv(os.path.join(VOC, "ice_morphology.csv"), ["attribute", "value", "label", "rule", "source"], morph_rows)
used = set()
for r in gen_rows + form_rows + tim_rows:
    used |= set(keys_in(" ".join(str(v) for v in r.values())))
used |= set(keys_in(" ".join(r["source"] for r in morph_rows)))
write_md(os.path.join(VOC, "ground_ice.md"), "Ground ice: genetic type, form, timing, morphology (V1)",
         """The Shur school keeps the **descriptive** term separate from the **genetic** one: Andersen et al. (2026, Table 1
and section 2.3.2) use 'massive' as a morphological term covering many genetic types, while French & Shur (2010,
section 4) classify ground ice by water source and freezing process (after Mackay 1972 / Johnston 1981). A record
therefore carries `ground_ice_form` (what is seen), optionally `ground_ice_genetic` (interpretation, with confidence
and evidence, e.g. isotopes, crystallography, gas) and `ice_timing` (epi-/syn-/anti-syngenetic). Bubble, clarity and
inclusion attributes follow Andersen et al. (2026) Tables 2-3 and Pihlainen & Johnston (1963) Table I C.

Russian equivalents are given only where a Russian normative or scientific text was opened (GOST 25100-95,
GOST 25100-2020, GOST R 58325-2018, Vtyurina 1974). Transliteration is a simplified BGN/PCGN scheme generated
by build.py.""",
         [("Genetic types (ground_ice_genetic.csv)", md_table(["code", "label", "broader", "definition", "source (location)", "Russian", "notes"],
            [[r["code"], r["label"], r["broader"], r["definition"], f"{r['source']} ({r['source_loc']})",
              (f"{r['ru_term']} ({r['ru_translit']})" if r["ru_term"] else ""), r["notes"]] for r in gen_rows])),
          ("Forms (ground_ice_form.csv)", md_table(["code", "label", "definition", "size / threshold", "source (location)", "notes"],
            [[r["code"], r["label"], r["definition"], r["size_or_threshold"], f"{r['source']} ({r['source_loc']})", r["notes"]] for r in form_rows])),
          ("Timing (ice_timing.csv)", md_table(["code", "label", "definition", "source (location)", "Russian"],
            [[r["code"], r["label"], r["definition"], f"{r['source']} ({r['source_loc']})", (f"{r['ru_term']} ({r['ru_translit']})" if r["ru_term"] else "")] for r in tim_rows])),
          ("Ice morphology attributes (ice_morphology.csv)", md_table(["attribute", "value", "label", "rule", "source"],
            [[r["attribute"], r["value"], r["label"], r["rule"], r["source"]] for r in morph_rows])),
          ("Size thresholds that differ between schemes", """
| body | threshold | source |
|---|---|---|
| ICE (NRC/ASTM) | visible ice > 1 inch (2.54 cm) thick | PJ1963 Table I C; AKDOT2007 Fig. 6-1 |
| ice matrix (Shur school) | > 50 % visible ice by volume | AND2026 Fig. 1, section 2.3, 5.3 |
| ice belt | >= 5 mm, no maximum | AND2026 section 2.2.5 |
| ice body | > 5 cm, usually <= 10 cm | AND2026 section 2.2.5 |
| massive tabular ice (Russian usage) | >= 30 cm thick | STE2010 p. 477 citing Vtyurin (1975) |
| massive ice bed | ice content >= 250 % (dry weight) | HAR1988 'ice, massive' p. 47 |
| sheet ice, Colville delta | 25-50 cm thick | SJ1998 p. 995 |
| solid ice (Colville system) | > 10 cm thick | SJ1998 Table 1 |
| field description of ground ice in cores | inclusions and layers > 10 cm | GOSTR58325 7.1.4 note |
| 'ice' (GOST) | <= 10 % (by volume) admixtures | GOST25100_95 section 3 |
| ice soil / ледогрунт | iciness > 0.80 | GOST25100_2020 Tables Б.26-Б.27 |
""")],
         used | {"STE2010", "SJ1998", "GOSTR58325", "GOST25100_95", "GOST25100_2020", "AKDOT2007"})

# ---------------------------------------------------------------------------------------------------------------
# V2 cryostructure
parent_by_cat = {C.C_NS: "CS_NS", C.C_SEG: "CS_SEG", C.C_MICRO: "CS_MICRO", C.C_MATRIX: "CS_IM"}
cs_rows = []
for c in C.CRYOSTRUCTURE:
    br = c.get("broader") or ("" if c["group"] == "category" else parent_by_cat[c["category"]])
    cs_rows.append(dict(code=c["code"], published_code=c["pub_code"], label=c["label"], category=c["category"], group=c["group"], broader=br,
                        definition=c["definition"], visible_ice=c["visible_ice"], size_rule=c["size_rule"], astm_equivalent=c["astm"],
                        synonyms=c["synonyms"], source=c["source"], source_loc=c["loc"], notes=c["notes"]))
hdr = ["code", "published_code", "label", "category", "group", "broader", "definition", "visible_ice", "size_rule", "astm_equivalent", "synonyms", "source", "source_loc", "notes"]
counts["cryostructure"] = write_csv(os.path.join(VOC, "cryostructure.csv"), hdr, cs_rows)
q_rows = [dict(attribute=a, value=v, label=l, rule=r, source=s) for a, v, l, r, s in C.QUALIFIERS]
counts["cryostructure_qualifiers"] = write_csv(os.path.join(VOC, "cryostructure_qualifiers.csv"), ["attribute", "value", "label", "rule", "source"], q_rows)
css_rows = [dict(code=a, published_code=b, label=c_, grade_range=d) for a, b, c_, d in C.CRYO_SOIL_STRUCTURE]
counts["cryogenic_soil_structure"] = write_csv(os.path.join(VOC, "cryogenic_soil_structure.csv"), ["code", "published_code", "label", "grade_range"], css_rows)
used = set()
for r in cs_rows + q_rows:
    used |= set(keys_in(" ".join(str(v) for v in r.values())))
write_md(os.path.join(VOC, "cryostructure.md"), "Cryostructure (V2)",
         """**Reference:** Andersen, Kanevskiy, Ping, Jorgenson, Rooney, Shur, Jastrow, Matamala & Jelinski (2026), SSSAJ 90:e70182
(AND2026) - Figure 1, Tables 1, 5 and 6 were read as page images. It consolidates Kanevskiy et al. (2011, 2013),
Shur & Jorgenson (1998), Shur et al. (2004), Murton & French (1994) and French & Shur (2010) and is co-authored by
Shur, Kanevskiy and Jorgenson, so it is used as the Shur-school reference. Kanevskiy et al. 2011/2013 themselves were
not opened (paywall); their micro-cryostructure series is also documented in Shur, Kanevskiy et al. (2010) AKDOT
report Fig. 3.3 (opened).

`code` is our stable identifier (prefix CS_ avoids the clashes LEN/MA between cryostructure and cryogenic soil
structure, and VN between 'vein' and size class 'very thin'). `published_code` is the AND2026 Table 6 code; composite
layered/lenticular codes (e.g. NWLAY, PWLEN) follow the Table 6 subtype rule. Category-level codes (CS_NS, CS_SEG,
CS_MICRO, CS_IM) and CS_RT exist so that coarse descriptions ('reticulate', 'no visible ice') can be stored without
inventing detail. A complete description follows AND2026 section 5.4: cryostructure grade + thickness class + type;
cryogenic soil structure grade + size + type; visible ice %.""",
         [("Cryostructure types (cryostructure.csv)", md_table(["code", "AND2026 code", "label", "category / group", "definition", "visible ice", "size rule", "ASTM", "source (location)", "notes"],
            [[r["code"], r["published_code"], r["label"], f"{r['category']} / {r['group']}", r["definition"], r["visible_ice"], r["size_rule"], r["astm_equivalent"],
              f"{r['source']} ({r['source_loc']})", r["notes"]] for r in cs_rows])),
          ("Qualifiers (cryostructure_qualifiers.csv)", md_table(["attribute", "value", "label", "rule", "source"],
            [[r["attribute"], r["value"], r["label"], r["rule"], r["source"]] for r in q_rows])),
          ("Cryogenic soil structure (cryogenic_soil_structure.csv)", md_table(["code", "AND2026 code", "label", "grade"],
            [[r["code"], r["published_code"], r["label"], r["grade_range"]] for r in css_rows]) +
           "\n\nSize classes (AND2026 Table 5): " + "; ".join(f"{a} {b}: granular/platy {c_} mm, blocky/lenticular {d} mm" for a, b, c_, d in C.CSS_SIZE)),
          ("Where the Shur-school sources disagree", """
1. **structureless vs porous.** Murton & French (1994, as reproduced in FS2010 Table 2) and Shur, Kanevskiy et al.
   (2010, Fig. 2.2 'porous (structureless)') use *structureless* for frozen sediment with NO visible ice.
   AND2026 assigns *structureless* to VISIBLE pore ice in mineral soil and *porous* to non-visible pore ice, while
   citing Murton & French (1994) for the visible definition. Legacy 'structureless' values cannot be mapped to ST or
   PS without the visibility statement -> CS_NS.
2. **micro threshold.** <=0.5 mm (FS2010 section 7; SHUR2010 p. 16; KAN2022 p. 4) vs <1 mm (AND2026 Table 1;
   STE2010 Fig. 3).
3. **size classes.** SJ1998 thickness classes (very fine <0.5, fine 0.5-<1, medium 1-3, coarse 3-5, large >5 mm)
   differ from AND2026 Table 5 (VN <1, TN 1-<2, M 2-<5, TK 5-<10, VK >=10 mm).
4. **ice belts.** Layered in older usage (SJ1998, STE2010 'layered/belt-like'); a separate type in AND2026, listed
   under 'segregation ice' in Table 6 but described as part of the ice-matrix category in section 2.2.5.
5. **dendromorphic** has no Table 6 code; it is drawn under 'Reticulate' in Fig. 1 and described under
   'Miscellaneous' in section 2.2.5.
6. **massive-agglomerate** is listed as a related term of both reticulate and suspended in AND2026 Table 1.
7. **micro-braided lenticular** (SHUR2010 sequence) was dropped from AND2026 Table 6.
8. **'massive'** means pore ice (no visible schlieren) in Russian usage and in the older Russian-derived North
   American usage (Bray et al. 2006 via AND2026), but massive ICE in AND2026 (code MA) - and 'massive' soil structure.
""")],
         used | {"FS2010", "SHUR2010", "KAN2022", "STE2010", "SJ1998", "KAN2011", "KAN2013", "MF1994"})

# ---------------------------------------------------------------------------------------------------------------
# V3 context
ctx_rows = [dict(code=c["code"], group=c["group"], label=c["label"], broader=c["broader"], definition=c["definition"], field_codes=c["field_codes"],
                 source=c["source"], source_loc=c["loc"], notes=c["notes"]) for c in X.CONTEXT]
counts["cryostrat_context"] = write_csv(os.path.join(VOC, "cryostrat_context.csv"),
                                        ["code", "group", "label", "broader", "definition", "field_codes", "source", "source_loc", "notes"], ctx_rows)
used = set()
for r in ctx_rows:
    used |= set(keys_in(" ".join(str(v) for v in r.values())))
write_md(os.path.join(VOC, "cryostrat_context.md"), "Cryostratigraphic context (V3)",
         """Position of a sample interval relative to the permafrost table, the permafrost genesis of the host, discontinuities,
pseudomorphs, cryostratigraphic unit types, and the Yedoma-domain stratigraphic units used by AWI/IRYP. Layer terms
follow French & Shur (2010) Fig. 1 (three-layer model of Shur et al. 2005 and four-layer model of Shur 1988); Shur
et al. (2005) itself was not opened. Field codes are those of Kanevskiy et al. (Arctic Data Center, Jago River 2018).
`group` separates independent attributes: an interval has one `layer`, optionally one `permafrost_genesis`, one
`popov_horizon`, any number of `feature`/`discontinuity` links, and a `strat_unit`.""",
         [("Terms", md_table(["code", "group", "label", "broader", "definition", "field codes", "source (location)", "notes"],
                             [[r["code"], r["group"], r["label"], r["broader"], r["definition"], r["field_codes"], f"{r['source']} ({r['source_loc']})", r["notes"]] for r in ctx_rows]))],
         used | {"SHUR2005", "POPOV1973"})

# ---------------------------------------------------------------------------------------------------------------
# V4 host sediment
hs_rows = []
for code, lab, lo, hi in SED.USDA_FRACTIONS:
    hs_rows.append(dict(code=code, kind="particle_size_fraction", label=lab, rule=f"{lo} <= d < {hi} mm" if hi != float('inf') else f"d >= {lo} mm",
                        nasis_code="", broader="", source="FB2012", source_loc="p. 2-45 (table read as image)"))
for code, nas, lab, rule in SED.TEXTURE_CLASSES:
    hs_rows.append(dict(code=code, kind="texture_class", label=lab, rule=rule + " (% of fine earth <2 mm)", nasis_code=nas, broader="",
                        source="AQP; FB2012", source_loc="aqp 2.3.2 R/texture.R ssc_to_texcl(); FB2012 p. 2-37 (codes)"))
for code, nas, lab, br in SED.TEXTURE_SUBCLASSES:
    hs_rows.append(dict(code=code, kind="texture_subclass", label=lab, rule="sand-size criteria not read (UNVERIFIED)", nasis_code=nas, broader=br,
                        source="FB2012", source_loc="p. 2-37"))
for code, lab, rng in SED.FRAGMENT_MODIFIERS:
    hs_rows.append(dict(code=code, kind="rock_fragment_modifier", label=lab, rule=f"rock fragments {rng} % by volume", nasis_code="", broader="",
                        source="FB2012", source_loc="p. 2-38"))
for code, lab, rule, br, src in SED.ORGANIC:
    hs_rows.append(dict(code=code, kind="organic_material", label=lab, rule=rule, nasis_code="", broader=br, source=src,
                        source_loc="p. 7 ('Mineral and Organic Soil Material'); ch. 3 'Kinds of Organic Soil Materials'" if src == "KST2022" else "Table II / App. A"))
for code, lab, rule, members in SED.LITH_FAMILIES:
    hs_rows.append(dict(code=code, kind="lithology_family", label=lab, rule=rule + ("; members: " + ", ".join(members) if members else "; no USDA member"), nasis_code="",
                        broader="", source="(this vocabulary)", source_loc="grouping defined here for field words"))
counts["host_sediment"] = write_csv(os.path.join(VOC, "host_sediment.csv"), ["code", "kind", "label", "rule", "nasis_code", "broader", "source", "source_loc"], hs_rows)
used = {"KST2022", "CSSC1998", "FAO2006", "SOILTEXTURE", "USDA_SSM2017", "PJ1963", "AND2026", "FM5472", "GOST25100_2020", "WENT_HAW", "WENT1922"}
write_md(os.path.join(VOC, "host_sediment.md"), "Host sediment: grain size and organic content (V4)",
         """**One reference scheme: USDA-NRCS soil texture** (Soil Survey Staff), with sand 2-0.05 mm, silt 0.05-0.002 mm, clay
<0.002 mm, the 12 texture classes, sand-size subclasses and rock-fragment modifiers of the Field Book (Schoeneberger
et al. 2012, v3.0; FB2012, opened from the soil-horizon helper's sources/), and the organic/mineral split of Keys to
Soil Taxonomy 13th ed. (2022): organic soil material >= 12 % organic C by weight. PROBE uses the Canadian System of Soil Classification (1998) cut since 2026-11-04: 17 % organic C, about 30 % organic matter.

Why this scheme: the most recent Shur-school standard (AND2026) is explicitly aligned with the USDA-NRCS Field Book,
and its cryogenic soil structure and size classes are Field-Book classes; the Shur-school engineering reports (SHUR2010,
STE2010) measure grain size by ASTM sieve/hydrometer and log USCS, which is crosswalked (crosswalks/xw_sediment.csv).
Texture-class boundaries are implemented from the NASIS particle-size estimator logic in the USDA-NCSS `aqp` R package
(2.3.2, ssc_to_texcl); the Soil Survey Manual (2017) text could not be opened (nrcs.usda.gov refused the connection).
The `soiltexture` R package draws the same classes with a 27.5 % (not 27 %) clay line - an implementation difference of
0.5 % clay that the PI should be aware of; we follow aqp/NASIS.

**Lithology families** (HS_FAM_*) are our own grouping for field words that are not USDA classes ('silt' meaning a
silty sediment, 'sandy silt', 'diamicton', 'loess-like', 'M+P silt', 'peaty silt'). They link one-to-many to USDA
classes and are always lossy.""",
         [("Terms (host_sediment.csv)", md_table(["code", "kind", "label", "rule", "NASIS code", "broader", "source (location)"],
                                                 [[r["code"], r["kind"], r["label"], r["rule"], r["nasis_code"], r["broader"], f"{r['source']} ({r['source_loc']})"] for r in hs_rows])),
          ("Organic-content thresholds in the crosswalked schemes", """
| scheme | organic threshold | source |
|---|---|---|
| USDA (reference) | organic soil material >= 12 % OC by weight (~20 % OM) | KST2022 p. 7 |
| USCS (via GOST App. E) | organic soil (OL/OH) >= 5 % organic matter by combustion; Pt if >50 % undecomposed organics | GOST25100_2020 E.3.5 |
| GOST 25100-2020 | mineral <3 % organic matter; organo-mineral 3-50 %; organic (peat) Ir >= 50 % | GOST25100_2020 3.11, 3.15, 3.17, Table Б.19 |
| Pihlainen & Johnston 1963 | 'organic silt' etc. for partly organic soils; peat by the muskeg guide | PJ1963 section 4.2.1 |
""")],
         used | {"FB2012", "AQP"} if "FB2012" in SRC and "AQP" in SRC else used)

# ---------------------------------------------------------------------------------------------------------------
# V5 ice content quantities
icq_rows = [dict(code=q["code"], label=q["label"], symbol=q["symbol"], unit=q["unit"], definition=q["definition"], basis=q["basis"],
                 formula=q["formula"], python=q["python"], source=q["source"], notes=q["notes"]) for q in Q.QUANTITIES]
counts["ice_content_quantities"] = write_csv(os.path.join(VOC, "ice_content_quantities.csv"),
                                             ["code", "label", "symbol", "unit", "definition", "basis", "formula", "python", "source", "notes"], icq_rows)
const_rows = [dict(name=a, value=b, unit=c_, source=d, notes=e) for a, b, c_, d, e in Q.CONSTANTS]
counts["ice_content_constants"] = write_csv(os.path.join(VOC, "ice_content_constants.csv"), ["name", "value", "unit", "source", "notes"], const_rows)
used = set()
for r in icq_rows + const_rows:
    used |= set(keys_in(" ".join(str(v) for v in r.values())))
write_md(os.path.join(VOC, "ice_content.md"), "Ice-content quantities and conversions (V5)",
         Q.INTRO,
         [("Quantities (ice_content_quantities.csv)", md_table(["code", "label", "symbol", "unit", "definition", "basis", "formula", "python", "source", "notes"],
                                                               [[r[h] for h in ["code", "label", "symbol", "unit", "definition", "basis", "formula", "python", "source", "notes"]] for r in icq_rows])),
          ("Constants and their assumptions (ice_content_constants.csv)", md_table(["name", "value", "unit", "source", "notes"],
                                                                                [[r["name"], r["value"], r["unit"], r["source"], r["notes"]] for r in const_rows])),
          ("Rule for derived values", Q.DERIVED_RULE)],
         used)

# ---------------------------------------------------------------------------------------------------------------
# crosswalks
xw_counts = {}
ru_rows = [dict(scheme="Russian cryotexture", source_term=cyr, source_translit=translit(cyr), source_gloss_en=en, target=t, relation=rel, ref=ref, notes=n)
           for cyr, en, t, rel, ref, n in XW.RU_CRYOTEXTURE]
ru_rows += [dict(scheme="Russian ground-ice type", source_term=cyr, source_translit=translit(cyr), source_gloss_en=en, target=t, relation=rel, ref=ref, notes=n)
            for cyr, en, t, rel, ref, n in XW.RU_ICE_TYPES]
ru_rows += [dict(scheme="GOST 25100-2020 iciness class", source_term=cyr, source_translit=translit(cyr), source_gloss_en=f"{en} ({grp}, {basis} {'>' + str(lo) if lo is not None else ''} {'<=' + str(hi) if hi is not None else ''})".strip(),
                 target="", relation="no-equivalent", ref="GOST25100_2020 Tables Б.25-Б.27", notes="class of a measured quantity; use icecontent.gost_iciness_class()")
            for grp, cyr, en, basis, lo, hi in XW.RU_ICINESS]
hdr = ["scheme", "source_term", "source_translit", "source_gloss_en", "target", "relation", "ref", "notes"]
xw_counts["xw_russian"] = write_csv(os.path.join(XWD, "xw_russian.csv"), hdr, ru_rows)

mf_rows = [dict(scheme="Murton & French 1994 cryostructure", source_term=a, source_label=b, target=t, relation=r, ref="MF1994 via FS2010 Fig. 5 / Table 2", notes=n)
           for a, b, t, r, n in XW.MF1994_CRYOSTRUCTURE]
mf_rows += [dict(scheme="Murton & French 1994 layered/lenticular descriptor", source_term=a, source_label=a, target=f"AND2026 Table 6 subtype {b}", relation=r,
                 ref="FS2010 Fig. 5B; AND2026 Table 6", notes="") for a, b, r in XW.MF1994_DESCRIPTORS]
for code, name, ftype, lo, hi, cs, t, r in XW.MF1994_CRYOFACIES:
    lim = "100 %" if lo == 100 else (f">{lo} to <={hi} %" if lo is not None else f"<={hi} %")
    mf_rows.append(dict(scheme="Murton & French 1994 cryofacies", source_term=code, source_label=f"{name} ({ftype}; VIC {lim}; cryostructures: {cs or '-'})",
                        target=t, relation=r, ref="MF1994 via FS2010 Table 4", notes="volumetric-ice-content class: also computed by icecontent.mf1994_cryofacies()"))
xw_counts["xw_murton_french_1994"] = write_csv(os.path.join(XWD, "xw_murton_french_1994.csv"),
                                               ["scheme", "source_term", "source_label", "target", "relation", "ref", "notes"], mf_rows)

nrc_rows = [dict(scheme="NRC (Pihlainen & Johnston 1963) / ASTM D4083", source_term=a, source_label=b, target=t, relation=r, ref=ref, notes=n)
            for a, b, t, r, ref, n in XW.NRC_ASTM]
nrc_rows += [dict(scheme="NRC/ASTM ice descriptor", source_term=a, source_label=a, target=t, relation=r, ref="PJ1963 Table I C; AKDOT2007 Fig. 6-1", notes="")
             for a, t, r in XW.NRC_DESCRIPTORS]
xw_counts["xw_nrc_astm"] = write_csv(os.path.join(XWD, "xw_nrc_astm.csv"), ["scheme", "source_term", "source_label", "target", "relation", "ref", "notes"], nrc_rows)

fl_rows = [dict(scheme="field log", source_term=a, target=t, relation=r, ref=ref, notes=n) for a, t, r, ref, n in XW.FIELD_LOG]
xw_counts["xw_field_log"] = write_csv(os.path.join(XWD, "xw_field_log.csv"), ["scheme", "source_term", "target", "relation", "ref", "notes"], fl_rows)

sed_rows = [dict(scheme=a, source_term=b, source_limits=c_, target=t, relation=r, ref=ref, notes=n) for a, b, c_, t, r, ref, n in XW.SEDIMENT_XW]
xw_counts["xw_sediment"] = write_csv(os.path.join(XWD, "xw_sediment.csv"), ["scheme", "source_term", "source_limits", "target", "relation", "ref", "notes"], sed_rows)

import data_crosswalks_legacy as XL  # noqa: E402
leg_rows = [dict(scheme=a, source_term=b, source_label=c_, target=t, relation=r, ref=ref, notes=n) for a, b, c_, t, r, ref, n in XL.SHUR_LEGACY]
xw_counts["xw_shur_school_legacy"] = write_csv(os.path.join(XWD, "xw_shur_school_legacy.csv"), ["scheme", "source_term", "source_label", "target", "relation", "ref", "notes"], leg_rows)

awi_rows = [dict(scheme="AWI/PANGAEA usage", pattern=p, canonical_term=c_, target=t, relation=r, notes=n) for p, c_, t, r, n in XW.AWI_TERMS]
xw_counts["xw_awi_pangaea_patterns"] = write_csv(os.path.join(XWD, "xw_awi_pangaea_patterns.csv"), ["scheme", "pattern", "canonical_term", "target", "relation", "notes"], awi_rows)

# validate every target code exists
known = {r["code"] for r in M.MATERIAL} | {r["code"] for r in gen_rows} | {r["code"] for r in form_rows} | {r["code"] for r in tim_rows} | \
        {r["code"] for r in cs_rows} | {r["code"] for r in ctx_rows} | {r["code"] for r in hs_rows} | {r["code"] for r in icq_rows}
bad = []
for name, rows in (("ru", ru_rows), ("mf", mf_rows), ("nrc", nrc_rows), ("field", fl_rows), ("sed", sed_rows), ("awi", awi_rows), ("legacy", leg_rows)):
    for r in rows:
        for t in filter(None, (r.get("target") or "").split("|")):
            t = t.strip()
            if t.startswith("AND2026") or "." in t or t.endswith("*"):
                continue
            if t not in known:
                bad.append((name, r.get("source_term") or r.get("pattern"), t))
rel_ok = {"exact", "broader", "narrower", "lossy", "no-equivalent"}
for rows in (ru_rows, mf_rows, nrc_rows, fl_rows, sed_rows, awi_rows, leg_rows):
    for r in rows:
        assert r["relation"] in rel_ok, r
if bad:
    print("UNKNOWN TARGET CODES:", bad)
    sys.exit(1)

# relation statistics
rel_stats = {}
for name, rows in (("xw_russian", ru_rows), ("xw_murton_french_1994", mf_rows), ("xw_nrc_astm", nrc_rows), ("xw_field_log", fl_rows),
                   ("xw_sediment", sed_rows), ("xw_awi_pangaea_patterns", awi_rows), ("xw_shur_school_legacy", leg_rows)):
    st = {}
    for r in rows:
        st[r["relation"]] = st.get(r["relation"], 0) + 1
    rel_stats[name] = st

xw_md = ["# Crosswalks to the Shur-school vocabularies", "",
         "Direction is always FROM another scheme TO our vocabularies. `relation` reads: the SOURCE term is "
         "*exact* / *broader* (covers the target and more) / *narrower* (a special case of the target) / *lossy* (overlap, "
         "limits differ) / *no-equivalent* relative to the target. Multiple targets are separated by `|`. Every row cites "
         "the opened source and location (`ref`). Russian rows carry Cyrillic, a generated transliteration and an English gloss.", "",
         "| file | rows | exact | broader | narrower | lossy | no-equivalent |", "|---|---|---|---|---|---|---|"]
for name, st in rel_stats.items():
    xw_md.append(f"| {name}.csv | {xw_counts[name]} | {st.get('exact', 0)} | {st.get('broader', 0)} | {st.get('narrower', 0)} | {st.get('lossy', 0)} | {st.get('no-equivalent', 0)} |")
xw_md += ["", "Soil horizons (USDA <-> WRB/FAO) are in `vocab/soil_horizon/crosswalk_usda_wrb.csv`; measurement variables in "
          "`vocab/measurement/measurement_variables.csv` (standards: PANGAEA, CF, MIxS, ISCN).", ""]
xw_md += ["## Older Shur-school usages (xw_shur_school_legacy.csv)", "", md_table(["scheme", "term", "description as read", "target", "relation", "ref", "notes"],
                                                                                [[r["scheme"], r["source_term"], r["source_label"], r["target"], r["relation"], r["ref"], r["notes"]] for r in leg_rows]), ""]
xw_md += ["## GSC Open File 6041 NRC codes as found", "", "See `xw_nrc_gsc_of6041.csv` (generated by build/build_xw_of6041.py from the OF6041 'Ground Ice' table; "
          "17 distinct GR_ICE_DES values, counts per value; combination semantics are our reading - OF6041 defines only single codes).", ""]
xw_md += ["## Russian (xw_russian.csv)", "",md_table(["source term", "translit", "English", "target", "relation", "ref", "notes"],
                                                      [[r["source_term"], r["source_translit"], r["source_gloss_en"], r["target"], r["relation"], r["ref"], r["notes"]] for r in ru_rows]), ""]
xw_md += ["## Murton & French 1994 (xw_murton_french_1994.csv)", "", md_table(["scheme", "term", "label", "target", "relation", "notes"],
                                                                               [[r["scheme"], r["source_term"], r["source_label"], r["target"], r["relation"], r["notes"]] for r in mf_rows]), ""]
xw_md += ["## NRC / ASTM D4083 (xw_nrc_astm.csv)", "", md_table(["scheme", "symbol", "description", "target", "relation", "ref", "notes"],
                                                               [[r["scheme"], r["source_term"], r["source_label"], r["target"], r["relation"], r["ref"], r["notes"]] for r in nrc_rows]), ""]
xw_md += ["## Field-log terms (xw_field_log.csv)", "", md_table(["term", "target", "relation", "ref", "notes"],
                                                               [[r["source_term"], r["target"], r["relation"], r["ref"], r["notes"]] for r in fl_rows]), ""]
xw_md += ["## Sediment schemes (xw_sediment.csv)", "", md_table(["scheme", "class", "limits", "target", "relation", "ref", "notes"],
                                                               [[r["scheme"], r["source_term"], r["source_limits"], r["target"], r["relation"], r["ref"], r["notes"]] for r in sed_rows]), ""]
xw_md += ["## AWI / PANGAEA usage (xw_awi_pangaea_patterns.csv; observed terms in crosswalks/xw_awi_pangaea_observed.csv)", "",
          md_table(["pattern", "canonical term", "target", "relation", "notes"], [[r["pattern"], r["canonical_term"], r["target"], r["relation"], r["notes"]] for r in awi_rows]), ""]
used = set()
for rows in (ru_rows, mf_rows, nrc_rows, fl_rows, sed_rows, leg_rows):
    for r in rows:
        used |= set(keys_in(r.get("ref", "") + " " + r.get("notes", "")))
used |= {"MF1994", "STR2014", "IRYP2"}
with open(os.path.join(XWD, "crosswalks.md"), "w", encoding="utf-8") as f:
    f.write("\n".join(xw_md) + md_refs(used))

counts.update(xw_counts)
with open(os.path.join(ROOT, "build", "build_counts.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["file", "rows"]); [w.writerow([k, v]) for k, v in counts.items()]
for k, v in counts.items():
    print(f"{k:32s} {v}")
for k, v in rel_stats.items():
    print(k, v)
