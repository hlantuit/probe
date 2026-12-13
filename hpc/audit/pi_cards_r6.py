"""authors' decision cards after round 6 (2026-10-29): one card per open scope or rule question, with the evidence a decision needs
(feedback of 2026-10-24: a card must be answerable on its own).

Each card shows what the reviewers found (in words, with page or line evidence), the sources (citation, link, abstract), the sites
(coordinates, Obu et al. 2019 permafrost zone, map link), what was sampled (material, depth, layer descriptions, frozen state),
what was measured, example logs for the rule cards, what each answer would change, and my recommendation. Answers are per card
(keep / drop / split / other options per card) with a note; the page saves them in the browser and downloads a CSV.

Run on Albedo (psdb env, read-only on the database): python hpc/audit/pi_cards_r6.py
Writes $PSDB/PROBE_decisions_r6.html and pi_cards_r6_items.csv.
"""
import csv
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

PSDB = Path("/path/to/psdb")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from audit_scope_pi import ZONE, eml_abstract, pangaea_abstract, pdf_abstract  # noqa: E402

UNIT = {"cm": 0.01, "mm": 0.001, "km": 1000.0}
DROP = ["drop", "drop", "Drop all of them (they go out of scope)"]
KEEP = ["keep", "keep", "Keep them as they are"]
SPLIT = ["split", "", "Split: keep some, drop others (say which in the note)"]
CANT = ["cant_tell", "", "Can't tell from what is shown here"]

# selections are SQL returning sample_id; 'py' names a function below for the rule cards
ITEMS = [
    {"id": "D01", "title": "Modern pollen traps (PANGAEA 869614)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:869614'",
     "found": ["Nichols & Stolze: modern airborne pollen counted in Tauber and Tuffy traps (column 'Sampler type: Tauber', device "
               "'Biological sample'). Found independently in batches 1, 17, 23 and 27.",
               "The samples are stored as sediment (MAT_SED, the default), but nothing was taken from the ground."],
     "q": "Should PROBE keep these pollen-trap samples?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "A trap catches pollen from the air: no ground, no permafrost property."},
    {"id": "D02", "title": "Offshore Herschel cores YC22_MR (Ruben & Mollenhauer 2024-25)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id IN ('src:pangaea:965371','src:pangaea:965375','src:pangaea:965377','src:pangaea:965391','src:pangaea:974231','src:pangaea:974859')",
     "found": ["Sediment and pore water from cores 'taken off the coast of Herschel Island' (event elevations -3 to -6 m), studied "
               "for carbon release to the water column (batches 20, 25).",
               "No permafrost is mentioned for the cores; this is the same class as the Colville subtidal cores you took out (PI D, 2026-10-27)."],
     "q": "Should PROBE keep the offshore YC22_MR cores?", "opts": [DROP, KEEP, SPLIT, CANT], "rec": "drop",
     "why": "Sea-floor sediment, consistent with your Colville subtidal decision."},
    {"id": "D02b", "title": "Transects from thaw slumps into the sea, Yukon coast (Juma et al., PANGAEA 994161)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:994161'",
     "found": ["Found while preparing D02 (same research group): stations named by distance offshore from Pia and Slump D "
               "(50 m to 2000 m), plus three samples labelled 'YC_23_Slump_D_Permafrost'. Not reviewed in round 6; the labels suggest "
               "nearshore sea-floor sediment plus a permafrost end-member from the slump."],
     "q": "Which samples of the slump-to-sea transects should PROBE keep?",
     "opts": [["split", "", "Keep the Slump D permafrost samples, drop the offshore stations"], DROP, KEEP, CANT], "rec": "split",
     "why": "The permafrost end-member is ground; the stations at 50-2000 m are sea floor (check the abstract on the card)."},
    {"id": "D03", "title": "Yukon-coast lagoon cores YC18 (Carnero-Bravo et al., PANGAEA 937361)",
     "sql": "SELECT s.sample_id FROM sample s JOIN sampling_feature f USING(sf_id) WHERE f.label_as_given LIKE 'YC18%'",
     "found": ["Event header: elevation -3.0 m, location 'South Beaufort Sea', percussion corer; keywords 'estuaries; Lagoon; "
               "marine sediments; Nearshore'. A 210Pb/137Cs sedimentation-rate study (batches 23, 27, 28).",
               "If kept, their 210Pb model ages also need moving from calibrated_age to pb210_age (a fix I make either way)."],
     "q": "Should PROBE keep the YC18 lagoon cores?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "Submerged lagoon sediment, not permafrost or active layer."},
    {"id": "D04", "title": "Degerö Stormyr mire, Sweden (PermHg compilation: Osterwalder 2017)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:zenodo:18483492' AND extra_as_given LIKE '%Osterwalder%'",
     "found": ["'Open boreal peatland' at 64.18 N in Västerbotten, south of the Swedish permafrost limit; the rows never mention "
               "permafrost or an active layer (batches 15, 27).",
               "You took out Siikaneva and the Golovatskaya bogs for the same reason; the Klaminder 2008 sites of the same compilation are already out."],
     "q": "Should PROBE keep the Degerö samples?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "A boreal mire outside permafrost, like Siikaneva."},
    {"id": "D05", "title": "Reindeer-grazed soils, Kutuharju, Finland (Windirsch 2022, PANGAEA 941904/941930)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id IN ('src:pangaea:941904','src:pangaea:941930')",
     "found": ["The paper behind the bundle is 'Impacts of reindeer on soil carbon storage in the seasonally frozen ground of "
               "northern Finland' (Boreal Env. Res. 28:207-226): seasonal frost, no permafrost (batch 24)."],
     "q": "Should PROBE keep these seasonally frozen soils?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "PROBE's scope is permafrost and its active layer; seasonal frost outside permafrost is out (your seasonal-frost rule)."},
    {"id": "D06", "title": "Lake and river water, BzPM 0725 Table A.2-12 (Lena Delta 2017)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:doi:10.2312/bzpm_0725_2018' AND (source_locator LIKE 'p217%' OR source_locator LIKE 'p218%')",
     "found": ["'Hydrochemical express-analyses' of lake, channel and river waters (Shallow Lake, Olenekskaya Channel ...). "
               "The Place cells are also misaligned across the page break, so lake names and coordinates are wrong (batches 8, 22)."],
     "q": "Should PROBE keep the water samples of this table?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "Surface water, out under your scope rules."},
    {"id": "D07", "title": "East Greenland deglaciation radiocarbon compilation (Wagner 2000, PANGAEA 763322)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:763322'",
     "found": ["A regional compilation of 14C dates (Håkansson 1975, Funder, Weidick) used for deglaciation history. The dated "
               "material is not given (typically raised marine shells or lake sediment); sites at a few metres a.s.l. "
               "Nothing ties a sample to permafrost ground (batches 9, 19)."],
     "q": "Should PROBE keep this compilation?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "No evidence of permafrost ground, and the dated material is unknown."},
    {"id": "D08", "title": "Kujjuarapik fen core KUJU_BF2 (C-PEAT, PANGAEA 928624)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:928624'",
     "found": ["KUJU_BF2: 'forested margin of peatland basin at southern limit of discontinuous permafrost zone. Minerotrophic "
               "forested fen after 1900 BP': permafrost is never stated for the core.",
               "The sibling core KUJU_PD2 (other datasets, about 880 samples, not on this card) is explicitly a "
               "'partially_thawed_permafrost_bog' and stays (batch 18)."],
     "q": "Should PROBE keep the fen core KUJU_BF2?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "Only PD2 is described as permafrost; BF2 is a fen at the margin."},
    {"id": "D09", "title": "Speleothems in the PFThaw compilation (Mark 2025, Arctic Data Center)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:adc:A27M0427G' AND (extra_as_given LIKE '%pele%' OR extra_as_given LIKE '%cave%')",
     "found": ["Cave calcite dated to reconstruct past permafrost thaw (Botovskaya cave, Lancaster Hole ...). The 'Sample Depth' "
               "is the position inside the stalagmite but is stored as depth below the surface; material is stored as sediment (batch 13)."],
     "q": "Should PROBE keep the speleothem records?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "A speleothem is a proxy for past thaw, not a sample of permafrost ground; its depth cannot be used as a ground depth."},
    {"id": "D10", "title": "Pasture topsoils, Maqin County, Tibetan Plateau (PANGAEA 936570)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:936570'",
     "found": ["0-10 cm topsoil at about 3970 m from Wang et al. (2009); the dataset never states permafrost or frozen ground "
               "for these sites (batches 9, 16). See the zone column for each site."],
     "q": "Should PROBE keep these topsoils?", "opts": [SPLIT, KEEP, DROP, CANT], "rec": "split",
     "why": "Keep the sites the Obu map puts in permafrost, drop the others: a topsoil there is active layer."},
    {"id": "D11", "title": "Nadym peat core placed in southern Siberia (Blyakharchuk 2021, PANGAEA 927715/934167)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id IN ('src:pangaea:927715','src:pangaea:934167')",
     "found": ["The header point 55.8833 N 87.8833 E lies far south of permafrost, but the core is named Nadym (NAD) and described "
               "as a 'frozen palsa mire': Nadym is near 65.5 N 72.5 E. Probably a coordinate error in the source (batch 10)."],
     "q": "What should PROBE do with the Nadym core?",
     "opts": [["move", "keep", "Move it to Nadym (about 65.5 N 72.5 E) with a 50 km radius and a note"],
              ["keep_as_given", "", "Keep the printed point and flag it"], DROP, CANT], "rec": "move",
     "why": "The name and the palsa description agree with each other and contradict the point."},
    {"id": "D12", "title": "Unfrozen boreholes at Blair Lakes, Tanana Flats (Alaska soils, 1993)",
     "sql": "SELECT s.sample_id FROM sample s JOIN sampling_feature f USING(sf_id) WHERE f.label_as_given LIKE 'TF-BL%'",
     "found": ["TF-BL-50M02-1993: every layer 0-5.8 m is FrostStatus U, water table at 1.8 m, thaw depth 8.26 m. Two of the three "
               "Blair Lakes 1993 holes are entirely unfrozen; the site class is 'Old PF Sandy' (batches 12, 16)."],
     "q": "Should PROBE keep the unfrozen Blair Lakes holes?",
     "opts": [["drop_unfrozen", "drop", "Drop the holes that are unfrozen throughout; keep any hole with a frozen layer"],
              ["keep_talik", "keep", "Keep them: 'Old PF' thawed ground is a talik under your talik rule"], CANT], "rec": "drop_unfrozen",
     "why": "They meet your round-5 rule (hole of 3 m or more, no frozen layer, water-bearing below 2 m)."},
    {"id": "D13", "title": "Eolian terrace exposures near Healy (Walker et al., Arctic Data Center A2X921M1C)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:adc:A2X921M1C'",
     "found": ["Frozen or permafrost is stated only for the Eight Mile Lake SIPRE hillslope cores; the exposures (Panguingue Creek, "
               "sampled in June) are terrace cuts in eolian sediment with no frozen state. 176 age-model rows are also linked to one sample (a loader fix) (batch 17)."],
     "q": "Which Healy samples should PROBE keep?",
     "opts": [["split", "", "Keep the Eight Mile Lake cores, drop the exposures"], KEEP, DROP, CANT], "rec": "split",
     "why": "Only the cores are tied to permafrost."},
    {"id": "D14", "title": "Soil-respired CO2 in passive traps (ITEX, Jespersen et al., Arctic Data Center A2FQ9Q664)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:adc:A2FQ9Q664'",
     "found": ["Radiocarbon of CO2 collected in passive traps at 50 cm: the sample is a gas, stored as sediment, and the depth "
               "sign is flipped (-50 cm stored as above the surface) (batch 16)."],
     "q": "Should PROBE keep the soil-gas radiocarbon?", "opts": [DROP, KEEP, CANT], "rec": "drop",
     "why": "PROBE holds samples of ground and ground ice; a soil-gas flux sample is a different kind of data."},
    {"id": "D15", "title": "Incubation subsamples (PANGAEA 945680)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:pangaea:945680'",
     "found": ["Subsamples taken after 60 days of incubation at 4 °C are stored as field samples with no incubation context; "
               "DNA concentrations are ng/µl of the extract (batch 20)."],
     "q": "What should PROBE keep from this dataset?",
     "opts": [["split", "", "Keep the day-0 (field-state) rows, drop the incubated time points"], KEEP, DROP, CANT], "rec": "split",
     "why": "Day-0 values describe the ground; incubated ones describe a lab experiment."},
    {"id": "D16", "title": "Hudson Bay Lowland auger holes that never reached permafrost (Tam 2009 thesis)",
     "sql": "SELECT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id='src:doc:lit__LIT-15dab63c89'",
     "found": ["Table 9 (p69) gives 'Average Depth to Permafrost' per site; for B5 it is N/A: the hand auger never reached "
               "permafrost. Other sites give a depth (batch 15)."],
     "q": "Which Tam 2009 sites should PROBE keep?",
     "opts": [["split", "", "Keep the sites where permafrost was reached, drop those marked N/A"], KEEP, DROP, CANT], "rec": "split",
     "why": "Where no permafrost was found, the soil is not shown to be active layer."},
    {"id": "R01", "title": "Rule: Yukon holes with water-bearing ground missed by the keyword list", "py": "yukon_water", "show": ["610-11"],
     "found": ["Your round-5 rule takes out holes of 3 m or more with no frozen record whose log names water-bearing ground below "
               "2 m. It looks only for 'saturated', 'water table', 'free water' and 'groundwater'.",
               "Logs also say 'H20 @ 3.4m', 'H2O at ...', 'water @ ...', 'seepage' and 'wet below 3.8m', and PF_LOCATIONS has a "
               "GW_TABLE column. Reviewers counted 85 holes with GW_TABLE of 2 m or more and no keyword, about 155 if 'wet below' "
               "is added (batches 11, 20, 26). The selection here uses the log text in the database."],
     "q": "How far should the water-bearing rule reach?",
     "opts": [["spellings", "drop", "Add the spellings H2O/H20/water @/seepage and the GW_TABLE column (water present)"],
              ["spellings_wet", "drop", "Also add 'wet' below 2 m (wet ground, no water named)"],
              ["as_is", "keep", "Keep the rule as it is"], CANT], "rec": "spellings",
     "why": "A named water level is the same evidence as 'water table'; 'wet' alone is weaker (wet silt can be frozen)."},
    {"id": "R02", "title": "Rule: layers the log itself calls seasonal frost", "py": "seasonal_layers", "show": ["543-1340", "543-1341", "681S1"],
     "found": ["Yukon 543-1340 and 543-1341 (drilled 10 May 2000): 0.1-1.2 m 'SILT (ML), frozen (seasonal)', then 'not frozen' "
               "or 'damp to moist' to 4.7 m. They survive because the seasonal layer ends 0.2 m past the 1.0 m margin, and the "
               "samples carry frozen_state 'frozen' (batches 14, 19, 27).",
               "OF 4924 681S1 (February 1973): frozen records to 1.6 m with 12 % ice, then 'Material Not Frozen' at 2.97-3.12 m (batches 23, 25)."],
     "q": "What should PROBE do with samples in a layer the log calls seasonal frost, over unfrozen ground?",
     "opts": [["drop_seasonal", "drop", "Drop the hole when its only frozen layer is named seasonal and unfrozen ground follows below (any depth)"],
              ["drop_15", "drop", "Also drop winter holes frozen only to 1.5 m with unfrozen ground below (like 681S1)"],
              ["as_is", "keep", "Keep the 1.0 m margin as it is"], CANT], "rec": "drop_seasonal",
     "why": "The log's own word 'seasonal' over unfrozen ground is direct evidence; the 1.5 m extension is a judgement call."},
    {"id": "R03", "title": "Rule: OF 4924 holes whose only ice statement is a surface 'Material Not Frozen'", "py": "of4924_mnf",
     "found": ["About 850 holes record a single ground-ice row 'Material Not Frozen' at 0-0.08 m and nothing else about frozen "
               "ground. The surface row is a description of the top few cm, not of the hole.",
               "Today the surface row is ignored, so these holes are in, under the rule 'a log that never states a frozen state stays in'."],
     "q": "How should a surface-only 'Material Not Frozen' row count?",
     "opts": [["ignore", "keep", "Ignore it: the hole has no frozen-state statement, so it stays in (as other unlogged holes)"],
              ["unfrozen", "drop", "Treat it as an unfrozen log: the hole goes out"], CANT], "rec": "ignore",
     "why": "0-0.08 m says nothing about the ground below; the hole's other records decide."},
    {"id": "R04", "title": "Rule: October holes and the winter-month window", "py": "october_holes",
     "found": ["Your seasonal-frost rule (decision 1a) treats frozen records within 1.0 m of the surface in holes drilled "
               "November-April as seasonal frost. October holes escape it, although ground is often frozen at the surface in October."],
     "q": "Should October count as a winter month for that rule?",
     "opts": [["add_october", "drop", "Yes: add October (surface-only frozen records in October holes are seasonal frost)"],
              ["as_is", "keep", "No: keep November-April"], CANT], "rec": "add_october",
     "why": "In the regions of these holes, freeze-back of the surface starts in late September to October."},
    {"id": "R05", "title": "Rule: material moved from organic to sediment on carbon estimated as LOI/2", "py": "loi_half",
     "found": ["Your decision I (2026-10-27): organic carbon below 12 % makes a sample sediment, above makes it organic, and only "
               "a measured carbon moves a sample down. The PANGAEA loader still uses LOI/2 as the carbon when no TOC or TC is "
               "given and moves 'peat' rows to sediment (Treat 863695 above all; batches 1, 17, 27)."],
     "q": "Should an LOI/2 estimate move a sample from organic to sediment?",
     "opts": [["no", "keep", "No: keep the source's material (peat stays organic) unless carbon was measured"],
              ["yes", "drop", "Yes: LOI/2 is good enough to apply the 12 % rule"], CANT], "rec": "no",
     "why": "That is how I read decision I; the conversion factor of LOI to carbon varies (0.4-0.58), so a 20 % LOI peat is ambiguous."},
    {"id": "R06", "title": "Rule: 'pore-water' and extract chemistry that is really a lab leachate", "py": "leachates",
     "found": ["The AWI 'Pore-water analyses of permafrost deposits' datasets (Schirrmeister & Siegert 2017, 14 datasets) describe a "
               "1:25 water leachate of freeze-dried sediment, not pore water; they are stored as pore-water samples with water "
               "concentrations (batch 16).",
               "Heslop et al. report DOC, NH4-N and PO4-P in a 100 g soil per 1 L extract, stored like in-situ water (batches 20, 26)."],
     "q": "How should PROBE hold leachate and extract chemistry?",
     "opts": [["note", "keep", "Keep, as sediment-extract values with the ratio in a basis note (not pore water)"],
              ["drop", "drop", "Drop them: not comparable with pore water or ground ice"], CANT], "rec": "note",
     "why": "The values are real and useful within their method; the error is only the label."},
]


# ------------------------------------------------------------------------------------------------ rule selections
WATER_NEW = re.compile(r"\bH[2Z]?[0O]\b|\bH20\b|\bH2O\b|seepage|water\s*@|water\s+at\b", re.I)
WATER_OLD = re.compile(r"\bsaturated\b|water\s*table|free\s+water|ground\s*water", re.I)
WET = re.compile(r"\bwet\b", re.I)
SEAS = re.compile(r"seasonal\w*\s*(?:frost|frozen)|seasonally\s*frozen|frozen\s*\(seasonal", re.I)
# a log row that points to frozen ground without a frozen_state (GINT_10859-02: 'becoming permafrost below 3.2 m (Vc<5%, Nbe)')
PF_WORDS = re.compile(r"permafrost|possibly frozen|probably frozen|\bV[xscr]\b|\bVc\s*<|\bN[bf]e?\b|\bNbn\b|\bice\b|\bICE\b", re.I)


def pf_hint(rows, below=None):
    """any row (deeper than 'below' m when given) whose text points to frozen ground other than seasonal frost"""
    return any(PF_WORDS.search(r[2] or "") and not SEAS.search(r[2] or "") and (below is None or (r[1] or r[0] or 0) > below)
               for r in rows)


def holes(c, source_id):
    """sf_id -> list of (top_m, bottom_m, text, frozen_state) for the intervals of one source, and the samples per sf"""
    iv = defaultdict(list)
    for sf, top, bot, unit, d, ice, fs in c.execute(
            """SELECT i.sf_id, p.top, p.bottom, p.unit, i.description_as_given, i.ice_description_as_given, i.frozen_state
               FROM interval i LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface'
               WHERE i.source_id = ?""", (source_id,)):
        f = UNIT.get(unit, 1.0)
        iv[sf].append((top * f if top is not None else None, bot * f if bot is not None else None,
                       " / ".join(x for x in (d, ice) if x), fs))
    return iv


def samples_of(c, sfs):
    out = set()
    sfs = list(sfs)
    for k in range(0, len(sfs), 900):
        part = sfs[k:k + 900]
        out |= {r[0] for r in c.execute(f"SELECT sample_id FROM sample WHERE sf_id IN ({','.join('?' * len(part))})", part)}
    return out


def out_now():
    return {r["sf_id"] for r in csv.DictReader(open(PSDB / "hpc/out/scope_sampling_features.csv", encoding="utf-8"))
            if r["scope"] != "permafrost_or_active_layer"}


def yukon_water(c):
    out, iv = out_now(), holes(c, "src:yukon:permafrost-geotech")
    sel, wet_only = set(), set()
    for sf, rows in iv.items():
        if sf in out or any(r[3] in ("frozen", "partially_frozen") for r in rows) or pf_hint(rows):
            continue
        depth = max((r[1] or r[0] or 0) for r in rows)
        if depth < 3.0:
            continue
        deep = [r for r in rows if (r[1] or r[0] or 0) >= 2.0]
        text = " ".join(r[2] for r in deep)
        if WATER_OLD.search(text):
            continue
        if WATER_NEW.search(text):
            sel.add(sf)
        elif WET.search(text):
            wet_only.add(sf)
    return sel, {"extra": f"{len(wet_only)} more holes ({len(samples_of(c, wet_only))} samples) say only 'wet' below 2 m"}


def seasonal_layers(c):
    out = out_now()
    sel = set()
    for src in ("src:yukon:permafrost-geotech", "src:gsc:of4924"):
        for sf, rows in holes(c, src).items():
            if sf in out:
                continue
            seas = [r for r in rows if SEAS.search(r[2] or "")]
            if not seas:
                continue
            seas_bot = max((r[1] or r[0] or 0) for r in seas)
            # a frozen row inside the seasonal layer is the same layer (Yukon 543-1340: PF_PERMAFROST_DESC 0.1-1.2 m 'frozen'
            # beside the soil log's 'frozen (seasonal)'); frozen ground deeper than it, or any permafrost or ice word, keeps the hole
            other_frozen = [r for r in rows if r not in seas and r[3] in ("frozen", "partially_frozen")
                            and (r[0] or 0) >= seas_bot - 0.05 and (r[1] or r[0] or 0) > seas_bot + 0.05]
            below_unf = [r for r in rows if (r[0] or 0) >= seas_bot - 0.05
                         and (r[3] == "unfrozen" or re.search(r"not frozen|unfrozen", r[2] or "", re.I))]
            if not other_frozen and below_unf and not pf_hint(rows, below=seas_bot + 0.05):
                sel.add(sf)
    return sel, {}


def of4924_mnf(c):
    out, sel = out_now(), set()
    for sf, rows in holes(c, "src:gsc:of4924").items():
        if sf in out:
            continue
        stated = [r for r in rows if r[3] or "frozen" in (r[2] or "").lower()]
        if stated and not pf_hint([r for r in rows if "not frozen" not in (r[2] or "").lower()]) and all("not frozen" in (r[2] or "").lower() and (r[1] or 0) <= 0.08 for r in stated):
            sel.add(sf)
    return sel, {}


def october_holes(c):
    out, sel = out_now(), set()
    month = {sf: d for sf, d in c.execute("SELECT sf_id, date_start FROM sampling_feature WHERE date_start LIKE '____-10%'")}
    for src in ("src:yukon:permafrost-geotech", "src:gsc:of4924", "src:ntgs:or2022-002"):
        for sf, rows in holes(c, src).items():
            if sf in out or sf not in month:
                continue
            fz = [r for r in rows if r[3] in ("frozen", "partially_frozen")]
            if fz and all((r[1] or r[0] or 0) <= 1.0 for r in fz) and not pf_hint(rows, below=1.0):
                sel.add(sf)
    return sel, {}


def loi_half(c):
    return {r[0] for r in c.execute("SELECT sample_id FROM sample WHERE note LIKE '%LOI / 2%' AND material_type_code = 'MAT_SED'")}, {"samples": True}


def leachates(c):
    ids = [r[0] for r in c.execute("""SELECT source_id FROM source WHERE citation LIKE 'Schirrmeister, Lutz; Siegert, Christine%Pore-water%'
                                      OR source_id IN ('src:doi:10.1080/17518369.2017.1305157', 'src:doi:10.5194/bg-12-4317-2015')""")]
    qs = ",".join("?" * len(ids))
    return {r[0] for r in c.execute(f"SELECT DISTINCT entity_id FROM occurrence WHERE entity_kind='sample' AND source_id IN ({qs})", ids)}, {"samples": True}


# ------------------------------------------------------------------------------------------------ the card
def card(c, it, sample_ids, lab, zones, extra):
    mat_l, sft_l, var_l = lab
    c.execute("DROP TABLE IF EXISTS temp.sel")
    c.execute("CREATE TEMP TABLE sel (sample_id TEXT PRIMARY KEY)")
    c.executemany("INSERT OR IGNORE INTO sel VALUES (?)", [(x,) for x in sample_ids])
    ctx = c.execute("""SELECT s.sample_id, s.label, s.material_type_code, s.sf_id, f.label_as_given, f.sf_type_code, f.site_id, st.name,
                              coalesce(f.lat, st.lat), coalesce(f.lon, st.lon), s.material_as_given, coalesce(s.collection_date, f.date_start),
                              s.frozen_state
                       FROM sel JOIN sample s USING(sample_id) JOIN sampling_feature f ON f.sf_id = s.sf_id
                       LEFT JOIN site st ON st.site_id = f.site_id""").fetchall()
    depth = {}
    for sid_, top, bot, val, unit in c.execute("""SELECT p.sample_id, p.top, p.bottom, p.value, p.unit FROM position p JOIN sel USING(sample_id)
                                                 WHERE p.axis = 'depth_below_surface'"""):
        f = UNIT.get(unit, 1.0)
        t = top if top is not None else val if val is not None else bot
        depth[sid_] = (t * f if t is not None else None, bot * f if bot is not None else None)
    srcs = Counter(r[0] for r in c.execute("SELECT o.source_id FROM occurrence o JOIN sel ON sel.sample_id = o.entity_id WHERE o.entity_kind = 'sample'"))
    varz = c.execute("SELECT m.variable_code, count(*) FROM measurement m JOIN sel USING(sample_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 12").fetchall()
    sources = []
    for sid, n in srcs.most_common(3):
        r = c.execute("SELECT doi, handle_or_url, citation, local_copy FROM source WHERE source_id = ?", (sid,)).fetchone()
        if not r:
            continue
        doi, url, cite, local = r
        if "10.1016/" in f"{sid} {doi or ''}".lower():          # Elsevier text stays out of this page (the authors' TDM commitment)
            abstract = ""
        elif sid.startswith("src:pangaea:"):
            abstract = pangaea_abstract(sid)
        elif (local or "").endswith(".xml"):
            abstract = eml_abstract(PSDB / local)
        elif (local or "").lower().endswith(".pdf"):
            abstract = pdf_abstract(PSDB / local, doi)
        else:
            abstract = ""
        sources.append({"id": sid, "cite": cite or sid, "link": url or (f"https://doi.org/{doi}" if doi else ""),
                        "abstract": (abstract or "")[:1500], "n": n})
    sites = Counter(x[6] for x in ctx)
    site_rows = []
    for site_id, n in sites.most_common():
        x = next(y for y in ctx if y[6] == site_id)
        z = zones.get(site_id) or {}
        zc = int(z.get("zone_at_point") or 0) if z else None
        zb = int(z.get("best_zone_within_tolerance") or 0) if z else None
        site_rows.append({"name": x[7] or site_id, "lat": x[8], "lon": x[9], "n": n,
                          "zone": ZONE.get(zc, "?") if zc is not None else "not mapped",
                          "near": ZONE.get(zb) if zb is not None and zb != zc else "", "sea": z.get("at_sea") == "1"})
    deps = [depth[x[0]][0] for x in ctx if depth.get(x[0], (None,))[0] is not None]
    sfs = sorted({x[3] for x in ctx})
    logs = []
    lab_of = {x[3]: x[4] or "" for x in ctx}
    named = [sf for sf in sfs if any(lab_of[sf].endswith(s) for s in it.get("show", []))]     # the holes the reviewers named first
    rest = [sf for sf in sfs if sf not in named]
    for sf in (named + rest[:: max(1, len(rest) // 4)])[:4] if it.get("py") else []:
        f = c.execute("""SELECT f.label_as_given, f.date_start, st.name, coalesce(f.lat, st.lat), coalesce(f.lon, st.lon)
                         FROM sampling_feature f LEFT JOIN site st USING(site_id) WHERE f.sf_id = ?""", (sf,)).fetchone()
        rows = []
        for top, bot, unit, d, ice, fs in c.execute(
                """SELECT p.top, p.bottom, p.unit, i.description_as_given, i.ice_description_as_given, i.frozen_state FROM interval i
                   LEFT JOIN position p ON p.interval_id = i.interval_id AND p.axis = 'depth_below_surface' WHERE i.sf_id = ?""", (sf,)):
            k = UNIT.get(unit, 1.0)
            rows.append((top * k if top is not None else None, bot * k if bot is not None else None,
                         " / ".join(x for x in (d, ice) if x)[:200], fs or ""))
        rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
        smp = [(x[1] or "", depth.get(x[0], (None, None))) for x in ctx if x[3] == sf][:6]
        logs.append({"label": f[0], "date": f[1], "site": f[2], "lat": f[3], "lon": f[4], "rows": rows[:14],
                     "samples": [{"label": a, "top": b[0], "bottom": b[1]} for a, b in smp]})
    ex = sorted(ctx, key=lambda x: (x[6] or "", depth.get(x[0], (None,))[0] or -1))
    step = max(1, len(ex) // 8)
    return {
        "id": it["id"], "title": it["title"], "found": it["found"], "q": it["q"], "opts": it["opts"], "rec": it["rec"], "why": it["why"],
        "n_samples": len(ctx), "n_sites": len(sites), "n_sf": len(sfs), "n_sources": len(srcs), "extra": extra.get("extra", ""),
        "sources": sources, "sites": site_rows[:12], "more_sites": max(0, len(site_rows) - 12),
        "zones": Counter(s["zone"] for s in site_rows).most_common(),
        "materials": [(mat_l.get(k, k or "not given"), n) for k, n in Counter(x[2] for x in ctx).most_common(6)],
        "mat_given": [k for k, _ in Counter(x[10] for x in ctx if x[10]).most_common(5)],
        "sf_types": [(sft_l.get(k, k or "not given"), n) for k, n in Counter(x[5] for x in ctx).most_common(4)],
        "frozen": Counter(x[12] or "not given" for x in ctx).most_common(4),
        "depth": ({"min": round(min(deps), 2), "median": round(statistics.median(deps), 2), "max": round(max(deps), 2), "n": len(deps)}
                  if deps else None),
        "dates": (lambda d: (d[0] + ("–" + d[-1] if d[-1] != d[0] else "")) if d else "")(sorted({str(x[11])[:4] for x in ctx if x[11]})),
        "variables": [(var_l.get(k, k), n) for k, n in varz],
        "logs": logs,
        "examples": [{"label": x[1] or x[4] or "", "site": x[7] or "", "top": depth.get(x[0], (None, None))[0],
                      "bottom": depth.get(x[0], (None, None))[1]} for x in ex[::step][:8]],
    }


def main():
    c = sqlite3.connect(f"file:{PSDB / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    lab = tuple(dict(c.execute("SELECT code, label FROM vocab_term WHERE slot = ?", (s,)))
                for s in ("material_type", "sampling_feature_type", "variable"))
    zones = {r["site_id"]: r for r in csv.DictReader(open(PSDB / "hpc/out/site_obu_extent.csv", encoding="utf-8"))}
    cards = []
    for it in ITEMS:
        extra = {}
        if it.get("py"):
            got, extra = globals()[it["py"]](c)
            ids = got if extra.get("samples") else samples_of(c, got)
        else:
            ids = {r[0] for r in c.execute(it["sql"])}
        x = card(c, it, ids, lab, zones, extra)
        cards.append(x)
        print(it["id"], x["n_samples"], "samples", x["n_sf"], "features", x["n_sources"], "sources", flush=True)
    out = PSDB / "outgoing" / "pi_checks"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "pi_cards_r6_items.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["item", "title", "n_samples", "n_features", "n_sources", "recommendation"])
        w.writerows([x["id"], x["title"], x["n_samples"], x["n_sf"], x["n_sources"], x["rec"]] for x in cards)
    data = json.dumps({"items": cards}, ensure_ascii=False, default=str)
    page = (HERE / "pi_cards_r6_template.html").read_text(encoding="utf-8").replace("__DATA__", data.replace("</", "<\\/"))
    f = out / "PROBE_decisions_r6.html"
    f.write_text(page, encoding="utf-8")
    print(json.dumps({"file": str(f), "cards": len(cards), "samples": sum(x["n_samples"] for x in cards), "KB": f.stat().st_size // 1000}))


if __name__ == "__main__":
    main()
