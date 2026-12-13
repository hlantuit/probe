"""Central corrections applied after every database load (first step of hpc/jobs/after_load.sh since 2026-10-16).

The audit of 2026-10-16 found faults that are not one loader's: a ratio basis, errors
inside the sources themselves, exact duplicates. They are corrected here, from the data, so that every source and every rebuild
gets the same treatment. Each correction keeps the value as given, writes what it did into qc_note (or the site note) with the
marker '[audit-fix:<rule>]', and is skipped on rows that already carry its marker: running the script twice changes nothing.

Rules
  cn_basis        every C/N column (stored as atomic, TOC/TN mass or c_n_ratio): per source and column, the median of
                  ratio / (TOC/TN) on the same samples decides: ~1.00 -> toc_tn_ratio_mass; ~1.167 -> cn_ratio_atomic;
                  neither -> cn_ratio_unspecified; an atomic column not testable and not stated molar -> cn_ratio_unspecified.
  dedupe          rows repeating (sample, variable, column as given, locator, statistic, value as given, source) are deleted
                  (one kept; one variable code can hold several columns, e.g. one per brGDGT compound or pollen taxon); a row that an
                  age assignment points to is never the one deleted.
  delta_swap      d18O and dD of the same sample stored in each other's column (source error: d18O < -60 with dD > -60):
                  the two variable codes are exchanged (PANGAEA 884614 MKh-00-10-I, 984854, ...).
  fraction_pct    sand + silt + clay of a sample summing to 0.9-1.1 under a percent unit are fractions: value_norm x100.
  zero_density    a bulk density of exactly 0 is a blank: no value.
  latlon_swap     sources whose coordinates are published with latitude and longitude exchanged (SOURCE_LATLON_SWAP).
  site_coords     positions stated by the source itself replace wrong published ones (hpc/site_coordinate_corrections.csv,
                  hpc/literature_site_corrections_applied.csv); rows without apply=yes wait for the authors.
  lon_sign        published longitudes with the wrong sign, checked against the named place (LON_SIGN).
  thousands_ages  ages printed with a thousands comma that a loader read as a decimal comma: x1000.
  impossible      flags (qc_flag questionable, value kept) on values the source gives but that cannot be: volumetric ice or water
                  above 100 %, fractions summing above 100 % beyond rounding, dry density above 2.65 g/cm3, d18O of water below -60
                  with no partner, TN above TOC (and the SC rules below).
  nodata_codes    9999 / 99999 / -9999 / -99999 stored as a surface elevation, a position or an error: no value (source-complete review, 2026-10-27).
  identity_flag   (verification round 6, 2026-10-29) an 'identity' normalisation whose value_norm differs from the value as given (float(value_as_given),
                  else value_num) is flagged questionable, value kept, unless the row is derived or a correction above changed it.
  identity_check  report only (R4): 'identity' normalisations whose value_norm differs from the value, or is empty.
Round 4 (2026-10-24): cn_basis also takes organic N as the partner, writes tc_tn_ratio_mass when the test ran on TC and flags rows
that print N/C ('cn_inverted'); site_widen also widens features whose data rows print their own position (row_points).
Round 5 (2026-10-27): cn_decided applies one decision per C/N column (hpc/cn_column_decisions.csv: the column's records, its
heading, the source's documentation; basis never stated = by mass, the authors); material_oc reclasses sediment with organic C >= 12 % as
organic soil material (MAT_ORG).
Source-complete review (source-complete review, 2026-10-27): impossible also flags organic or total C above 60 %, TN at or above TOC (TC where no TOC)
beyond rounding, C/N below 3 (printed, or TOC/TN with C >= 1 %), negative concentrations, wet-basis ice / water contents above 100 %,
TOC above TC and organic C above LOI or organic matter, grain-size classes summing above 100 % beyond rounding (the > 110 % check of
fraction_pct moved here); it runs before material_oc, so that a flagged value does not decide a material. nodata_codes empties the
no-data codes 9999 / 99999 / -9999 / -99999 stored as elevations, positions and errors. material_oc works both ways (authors' decision I):
organic-coded samples with measured OC < 12 % are MAT_SED.
Round 6 (verification round 6, 2026-10-29): impossible also flags loss on ignition above 100 %, a wet density DBD / (1 - w_wet) above 2.7 g/cm3 (both rows),
any single grain-size class above 100 % and derived class fractions (differences of one cumulative curve) summing above 100 % beyond
rounding; identity_flag (above) runs before impossible.
Round 7 (R7 2026-10-29, fixcheck_051): material_oc follows the rule of pangaea_adapter.row_oc exactly (decision R05 and its refinement):
only a measured TOC (else TC) below 12 %, or with no measured carbon an LOI below 20.7 %, moves a sample out of MAT_ORG; a carbon
computed from LOI never does, and an earlier demotion on such a carbon is reverted.

Cut of 2026-11-04 (G. Hugelius, the authors): material_oc takes its cut from hpc/material_cut.py, 17 % organic C (Canadian System of Soil
Classification) and, without a measured carbon, 30 % organic matter or LOI, both ways; the 12 % / 20.7 % above are the earlier cut.

Review of the release (2026-11-04: two independent reviews of the analysis layer of the release):
  variable_split  LOI at 950 C -> loss_on_ignition_950; pH in CaCl2 / KCl / saturated paste -> ph_cacl2 / ph_kcl / ph_paste (column as given).
  ena_depths      ENA sample depths below 100 m are elevations or another unit: position removed, sample note.
  impossible      also: finite 14C above 55 ka, calibrated ages above 56 ka, d13C of organic C, d18O / dD of water, pH, sorting outside
                  their possible range; dry-basis water or ice above 5,000 % on a sample not coded ice; derived classes below 0; a grain
                  density that is one constant for a whole source; a printed C/N of 0.
  consistency     note only (flag unchanged): dry density + water content over 1.15 of the volume, volumetric ice above what they allow,
                  visible above volumetric ice, a printed TOC/TN 20 % off TOC / TN.
  material_ice    MAT_ICE with a dry-basis water or ice content below 50 % -> MAT_SED.
  material_oc     a TOC whose column names an elemental analysis as well as LOI ('C ea (%) and LOI') is measured, not an estimate.

Comments of a co-author (2026-11-05):
  method_fill     every excess-ice value carries the method its source states (Shur et al. 2021 procedure, decanted water, density ratio,
                  or 'not stated by the source'); Grinter 2017 'VWC (%)' of ice-wedge ice, filed as excess ice, is a volumetric water content.
  impossible      also: excess ice above 100 % of the frozen volume.
Comments of a co-author, decided by the decision of the authors (2026-11-07):
  dry_from_wet    a dry-basis water content derived from the wet-basis one, 100 w / (100 - w), for samples with no dry-basis value
                  (is_derived = 1, the wet value kept as given); samples that carry both check the formula.
Run: $PY hpc/corrections.py [--db db/psdb.gpkg] [--dry-run]   -> hpc/out/summary_corrections.json
"""
import argparse
import json
import math
import re
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "schema"))
from gidb import gpkg  # noqa: E402
from material_cut import ORG_OC_PCT, ORG_OM_PCT, OM_TO_OC, CUT_REF  # noqa: E402

TODAY = date.today().isoformat()
# sources whose published coordinates exchange latitude and longitude (checked against the site description: the Usinsk mire,
# Komi Republic, lies at about 65.67 N 57.42 E; PANGAEA gives 57.42 N 65.67 E)
SOURCE_LATLON_SWAP = {"src:pangaea:927717": "Usinsk mire: PANGAEA latitude/longitude exchanged",
                      "src:pangaea:890536": "Usinsk mire: PANGAEA latitude/longitude exchanged"}
FRACTIONS = ("sand_fraction", "silt_fraction", "clay_fraction", "gravel_fraction")
DENSITIES = ("dry_bulk_density", "wet_bulk_density", "frozen_bulk_density", "bulk_density_unspecified")


def marked(note, rule):
    return f"[audit-fix:{rule}]" in (note or "")


def note_add(note, rule, text):
    return ((note + " | ") if note else "") + f"[audit-fix:{rule}] {text} ({TODAY})"


RATIO_CODES = ("cn_ratio_atomic", "toc_tn_ratio_mass", "c_n_ratio")


def cn_basis(c, out):
    """A C/N column is classed by testing it against C/N by mass on the same samples of its source: per source and column, the
    median of ratio / (TOC/TN) (TC/TN where TOC is missing) is ~1.00 for a mass ratio and ~1.167 (14.007/12.011) for an atomic
    one. Columns stored as atomic, as TOC/TN by mass or as c_n_ratio all go through the test (round 2, R2-13/28/29: Wetterich
    907401 and the Leins thesis print atomic ratios under a TOC/TN heading).
    Audit R4 (2026-10-24): the nitrogen partner can be organic N (818008 'N org': C/N = TOC/N org, pangaea_042/109); a mass ratio
    that was tested on TC because the samples have no TOC is tc_tn_ratio_mass, not toc_tn_ratio_mass (column check HC057,
    832973); a row that prints TN/TOC instead of TOC/TN (877882: 0.081 = 0.462/5.68 on 8 rows) is flagged questionable, value kept,
    and left out of the column's median."""
    vals = defaultdict(dict)
    ph = ",".join("?" * len(RATIO_CODES))
    for mid, s, src, var, vag, x in c.execute(
            f"SELECT measurement_id, sample_id, source_id, variable_code, COALESCE(variable_as_given, ''), value_norm FROM measurement "
            f"WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND value_norm IS NOT NULL "
            f"AND variable_code IN ({ph}, 'total_organic_carbon', 'total_nitrogen', 'organic_nitrogen', 'total_carbon')", RATIO_CODES):
        key = var if var not in RATIO_CODES else ("ratio", vag)
        vals[(src, s)].setdefault(key, (var, x, mid))
    ratios, inverted = defaultdict(list), {}
    for (src, s), d in vals.items():
        tn = (d.get("total_nitrogen") or d.get("organic_nitrogen") or (None, None, None))[1]
        toc = d.get("total_organic_carbon")
        cc = (toc or d.get("total_carbon") or (None, None, None))[1]
        if not tn or not cc or tn <= 0.01:
            continue
        for k, (var, x, mid) in d.items():
            if isinstance(k, tuple) and x:
                if cc / tn >= 3 and abs(x * tn / cc - 1) > 0.5 and abs(x - tn / cc) <= max(0.002, 0.05 * tn / cc):
                    inverted[mid] = (x, tn, cc, "TOC" if toc else "TC")      # the row prints N/C: not tested, flagged below
                    continue
                ratios[(src, k[1])].append((x / (cc / tn), "TOC" if toc else "TC"))
    res = Counter()
    rows = c.execute(f"SELECT measurement_id, source_id, variable_code, COALESCE(variable_as_given, ''), qc_note FROM measurement "
                     f"WHERE variable_code IN ({ph})", RATIO_CODES).fetchall()
    for mid, src, var, vag, qn in rows:
        if mid in inverted and not marked(qn, "cn_inverted"):
            x, tn, cc, cname = inverted[mid]
            qn = note_add(qn, "cn_inverted", f"the source prints {x:g} where C/N on this row is {cc / tn:.3g} ({cname} {cc:g} / N {tn:g}): "
                                             f"the value equals N/C ({tn / cc:.3g}), an inverted ratio; value kept as given")
            c.execute("UPDATE measurement SET qc_flag = 'questionable', qc_note = ? WHERE measurement_id = ?", (qn, mid))
            res["rows flagged: N/C printed as C/N"] += 1
        if marked(qn, "cn_basis") or marked(qn, "cn_decided"):
            continue                                   # decided once, by this rule or by the column table (cn_decided)
        stated_molar = any(k in vag.lower() for k in ("molar", "mol/mol", "atomic", "[mol"))
        r = [x for x, _ in ratios.get((src, vag), [])]
        on_tc = sum(b == "TC" for _, b in ratios.get((src, vag), [])) > len(r) / 2
        med = statistics.median(r) if len(r) >= 3 else None
        if med is not None and 0.93 <= med <= 1.07 and on_tc:
            new, why = "tc_tn_ratio_mass", (f"equals TC/TN by mass on this source's samples, which have no TOC (median ratio {med:.3f}, "
                                            f"n={len(r)}): a total-carbon ratio, not TOC/TN")
        elif med is not None and 0.93 <= med <= 1.07:
            new, why = "toc_tn_ratio_mass", f"equals C/N by mass on this source's samples (median ratio {med:.3f}, n={len(r)})"
        elif med is not None and 1.10 <= med <= 1.24:
            new, why = "cn_ratio_atomic", f"equals C/N by mass x 14.007/12.011, an atomic ratio (median ratio {med:.3f}, n={len(r)})"
        elif var != "cn_ratio_atomic":
            if med is None:
                continue                               # a TOC/TN column with nothing to test it against keeps its stated basis
            new, why = "cn_ratio_unspecified", f"matches neither the mass nor the atomic ratio (median ratio {med:.3f}, n={len(r)})"
        elif stated_molar:
            continue
        elif med is None:
            new, why = "cn_ratio_unspecified", "basis not stated and no TOC (or TC) and TN on the same samples to test it"
        else:
            new, why = "cn_ratio_unspecified", f"matches neither the mass nor the atomic ratio (median ratio {med:.3f}, n={len(r)})"
        if new == var:
            continue
        c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?",
                  (new, note_add(qn, "cn_basis", f"was {var}: {why}"), mid))
        res[f"{var} -> {new}"] += 1
    out["cn_basis"] = dict(res)


CN_DECISIONS = ROOT / "hpc" / "cn_column_decisions.csv"


def cn_decided(c, out):
    """C/N pass of 2026-10-27 (cn_check; hpc/audit/cn_decisions.py): one decision per source column, from the column's
    own records, then the heading or parameter comment, the carbon the source measured and its documentation (local model, quotes
    verified). A basis the source never states is taken as by mass (decision of the authors, 2026-10-27; the paper says so). Runs after cn_basis and
    overrides it for the columns in the table, except where cn_basis tested the column on its own numbers in this load (a median
    ratio: the table was built on an older load, and the Mahony thesis had no carbon then); rows printing N/C (cn_inverted) keep their flag."""
    import csv
    n = Counter()
    if not CN_DECISIONS.exists():
        out["cn_decided"] = {"missing": str(CN_DECISIONS)}
        return
    ph = ",".join("?" * len(RATIO_CODES + ("tc_tn_ratio_mass", "cn_ratio_unspecified")))
    for d in csv.DictReader(open(CN_DECISIONS, encoding="utf-8")):
        for mid, var, qn in c.execute(f"SELECT measurement_id, variable_code, qc_note FROM measurement WHERE source_id = ? "
                                      f"AND COALESCE(variable_as_given, '') = ? AND variable_code IN ({ph})",
                                      (d["source_id"], d["variable_as_given"], *RATIO_CODES, "tc_tn_ratio_mass", "cn_ratio_unspecified")).fetchall():
            tested = re.search(r"\[audit-fix:cn_basis\][^|]*median ratio", qn or "")
            if var == d["code"] or marked(qn, "cn_decided") or tested:
                continue                       # a column tested on its own numbers (cn_basis, this load) keeps that result
            c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?",
                      (d["code"], note_add(qn, "cn_decided", f"was {var}: {d['evidence']}"), mid))
            n[f"{var} -> {d['code']}"] += 1
    out["cn_decided"] = dict(n)


# (source-complete review, 2026-10-27, Palmtag) LOI between 550 and 950 C is a carbonate proxy, not organic matter: it never stands in for organic carbon
LOI_950 = "(m.variable_code = 'loss_on_ignition' AND COALESCE(m.variable_as_given, '') LIKE '%950%')"
# (R7 2026-10-29, decision R05 refined; cut of 2026-11-04) the LOI below which a sample with no measured carbon is mineral: the organic-matter
# equivalent of the cut (hpc/material_cut.py); the same number as hpc/pangaea_adapter.py LOI_MINERAL_PCT (hpc/tests/test_r7_lit.py)
LOI_MINERAL_PCT = ORG_OM_PCT
# a carbon row whose own column or derivation names LOI (or a prediction) is an estimate, not a measured carbon
_OC_FROM_LOI = re.compile(r"(?i)\bLOI\b|loss[\s-]+on[\s-]+ignition|predict")
# (critique 2026-11-04) ... unless the column names an elemental analysis too: Palmtag 'C ea (%) and LOI' holds the elemental-analyser C
# where one was run and an LOI estimate where not, and its adapter codes the two apart (total_organic_carbon / organic_carbon_from_loi);
# reading the TOC rows as estimates demoted 11 samples with a measured C of 17-21 % on their LOI
_OC_MEASURED_TOO = re.compile(r"(?i)\bC\s*ea\b|elemental")
# the LOI-to-C factor a derivation states ('C = 0.524 x LOI', 'OC = 50 % of the organic matter by loss on ignition'): with it the LOI is
# known exactly (C / factor), and the LOI rule applies when the sample has no LOI row of its own (Heslop 2017, 16 samples, OC 1.5-2.5 %)
_LOI_FACTOR = (re.compile(r"(?i)(?<![\d.])(0?\.\d+)\s*[x×*]\s*(?:LOI|loss on ignition|organic matter|OM)\b"),
               re.compile(r"(?i)(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*%\s*of\s+(?:the\s+)?(?:organic\s+matter|LOI)\b"))


def loi_factor(text):
    """the LOI-to-organic-C factor stated in a derivation, or None (only a plausible factor, 0.3-0.6)"""
    m = _LOI_FACTOR[0].search(text or "")
    if m:
        f = float(m.group(1))
    else:
        m = _LOI_FACTOR[1].search(text or "")
        f = float(m.group(1)) / 100 if m else None
    return f if f and 0.3 <= f <= 0.6 else None


def material_oc(c, out):
    """Audit R5 sweep S7 (2026-10-27): a sample coded sediment whose organic carbon is at or above the cut (ORG_OC_PCT, 17 % by weight
    since 2026-11-04; 12 % before) is organic soil material by our own vocabulary (MAT_ORG): Treat 863695, Alaska A21V5BG5T, PermHg and others (4,873 samples). material_as_given
    is kept, the sample note says what changed. Values flagged questionable (impossible runs first) are left out.
    (R7 2026-10-29, fixcheck_051; authors' decision I, R05 and its refinement of 2026-10-29) the rule is now exactly that of
    hpc/pangaea_adapter.py row_oc:
      sediment -> MAT_ORG: the organic C is the median TOC; else the median C computed from LOI or predicted (organic_carbon_from_loi,
        C-PEAT 'Computed/Converted', a carbon whose column or derivation names LOI); else LOI or organic matter x OM_TO_OC (LOI >= 30 %); >= ORG_OC_PCT.
      MAT_ORG -> MAT_SED: only a MEASURED carbon below ORG_OC_PCT (the median TOC; else the median TC, an upper bound of the organic C), or,
        with no measured carbon, an LOI below LOI_MINERAL_PCT (30 %, the organic-matter equivalent of the cut); with no LOI row,
        the LOI that a carbon computed from LOI implies when its derivation states the factor ('C = 0.524 x LOI'). A carbon
        computed from LOI, or an LOI or organic matter read as carbon, never moves a sample out of MAT_ORG (before, organic_carbon_from_loi counted as
        measured: PANGAEA 927975 LOI 21.8 %, C 11.3 % 'Computed/Converted' was demoted).
    A sample this step demoted in an earlier run that the rule no longer demotes is set back to MAT_ORG (note material_oc_r7)."""
    vals = defaultdict(lambda: defaultdict(list))
    for smp, mat, var, v, vag, der in c.execute(f"""SELECT s.sample_id, s.material_type_code, m.variable_code, m.value_norm,
                                         COALESCE(m.variable_as_given, ''), COALESCE(m.derivation, '') FROM sample s
                                         JOIN measurement m ON m.sample_id = s.sample_id
                                         WHERE m.unit_norm = 'percent' AND m.value_norm IS NOT NULL AND COALESCE(m.qc_flag, '') <> 'questionable'
                                         AND COALESCE(m.statistic, 'value') IN ('value', 'mean') AND s.material_type_code IN ('MAT_SED', 'MAT_ORG', 'MAT_CORE')
                                         AND m.variable_code IN ('total_organic_carbon', 'total_carbon', 'organic_carbon_from_loi',
                                         'organic_matter_content', 'loss_on_ignition') AND NOT {LOI_950}"""):
        if var == "organic_carbon_from_loi" or (var in ("total_organic_carbon", "total_carbon") and (
                (_OC_FROM_LOI.search(vag) and not _OC_MEASURED_TOO.search(vag)) or _OC_FROM_LOI.search(der))):
            kind = "oc_est"
            f = loi_factor(der)
            if f:
                vals[(smp, mat)]["loi_implied"].append(v / f)
        else:
            kind = {"total_organic_carbon": "toc", "total_carbon": "tc", "loss_on_ignition": "loi", "organic_matter_content": "om"}[var]
        vals[(smp, mat)][kind].append(v)
    n = Counter()
    for (smp, mat), k in vals.items():
        med = {x: statistics.median(vs) for x, vs in k.items()}
        if "toc" in med:
            oc, oc_how = med["toc"], "organic C"
        elif "oc_est" in med:
            oc, oc_how = med["oc_est"], "organic C computed from LOI"
        elif "loi" in med or "om" in med:
            oc = statistics.median([v * OM_TO_OC for x in ("loi", "om") for v in k.get(x, [])])
            oc_how = f"organic C estimated from LOI or organic matter (x {OM_TO_OC:.3g}: {ORG_OM_PCT:g} % organic matter = {ORG_OC_PCT:g} % C)"
        else:
            oc, oc_how = None, None
        down = None
        if "toc" in med or "tc" in med:
            x = "toc" if "toc" in med else "tc"
            if med[x] < ORG_OC_PCT:
                what = "organic C" if x == "toc" else "total C (an upper bound of the organic C)"
                down = (med[x], f"measured {what} {med[x]:.3g} % < {ORG_OC_PCT:g} %, mineral soil material ({CUT_REF}; PI decision I, "
                                "SC 2026-10-27; R05 2026-10-29)")
        elif ("loi" in med or "loi_implied" in med) and med.get("loi", med.get("loi_implied")) < LOI_MINERAL_PCT:
            lv = med.get("loi", med.get("loi_implied"))
            how = "loss on ignition" if "loi" in med else "loss on ignition (organic C / the LOI-to-C factor its derivation states)"
            down = (lv, f"{how} {lv:.3g} % < {LOI_MINERAL_PCT:g} % and no measured carbon: below the organic-matter equivalent of "
                        f"{ORG_OC_PCT:g} % organic C, mineral soil material ({CUT_REF}; PI decision I; R05 refined 2026-10-29)")
        if mat == "MAT_SED" and (down is None or (oc is not None and oc >= ORG_OC_PCT)):
            note = c.execute("SELECT note FROM sample WHERE sample_id = ?", (smp,)).fetchone()[0]
            if marked(note, "material_oc"):
                if down is None and "[audit-fix:material_oc] was MAT_ORG" in (note or "") and not marked(note, "material_oc_r7"):
                    # (R7) demoted by the older rule on a carbon computed from LOI (or LOI / 2): back to MAT_ORG
                    c.execute("UPDATE sample SET material_type_code = 'MAT_ORG', note = ? WHERE sample_id = ?",
                              (note_add(note, "material_oc_r7", f"back to MAT_ORG: no measured carbon < {ORG_OC_PCT:g} % and no LOI < {LOI_MINERAL_PCT:g} % "
                                                                "(a carbon computed from LOI never moves a sample out of MAT_ORG; PI R05 refined "
                                                                "2026-10-29)"), smp))
                    n["MAT_SED -> MAT_ORG (earlier demotion reverted, R7)"] += 1
                continue
            if oc is not None and oc >= ORG_OC_PCT:
                c.execute("UPDATE sample SET material_type_code = 'MAT_ORG', note = ? WHERE sample_id = ?",
                          (note_add(note, "material_oc", f"was MAT_SED: {oc_how} {oc:.3g} % >= {ORG_OC_PCT:g} %, organic soil material ({CUT_REF})"), smp))
                n["MAT_SED -> MAT_ORG"] += 1
        elif mat == "MAT_ORG" and down is not None:
            note = c.execute("SELECT note FROM sample WHERE sample_id = ?", (smp,)).fetchone()[0]
            if marked(note, "material_oc"):
                continue
            c.execute("UPDATE sample SET material_type_code = 'MAT_SED', note = ? WHERE sample_id = ?",
                      (note_add(note, "material_oc", f"was MAT_ORG: {down[1]}"), smp))
            loi_rule = "loss on ignition" in down[1]
            n["MAT_ORG -> MAT_SED" + (f" (LOI < {LOI_MINERAL_PCT:g} %, no measured C)" if loi_rule else "")] += 1
            if down[0] < 3 and not loi_rule:
                n["of which C < 3 %"] += 1
        elif mat == "MAT_ORG" and oc is not None and oc < ORG_OC_PCT:
            n[f"MAT_ORG with OC < {ORG_OC_PCT:g} % from an estimate only (kept)"] += 1
        elif mat == "MAT_CORE" and "toc" in med and med["toc"] >= ORG_OC_PCT:
            # (decision of the authors, 2026-10-29) frozen peat is MAT_ORG: the ADC 'bulk frozen sample' default yields to a MEASURED organic C at or above the cut,
            # also where the row's texture column says mineral or organic-mineral (A21V5BG5T 272, A2XP6V496 27, A22F7JS4S 23 ...); the frost
            # status lives in frozen_state
            note = c.execute("SELECT note FROM sample WHERE sample_id = ?", (smp,)).fetchone()[0]
            if marked(note, "material_oc") or "bulk frozen sample" not in (note or ""):
                continue
            c.execute("UPDATE sample SET material_type_code = 'MAT_ORG', note = ? WHERE sample_id = ?",
                      (note_add(note, "material_oc", f"was MAT_CORE (bulk frozen sample): measured organic C {med['toc']:.3g} % >= {ORG_OC_PCT:g} %, "
                                                     f"organic soil material; frozen peat ({CUT_REF}; PI 2026-10-29)"), smp))
            n["MAT_CORE -> MAT_ORG (frozen peat, measured C)"] += 1
    out["material_oc"] = dict(n)


def dedupe(c, out):
    keep_ids = {r[0] for r in c.execute("SELECT based_on_measurement_id FROM age_assignment WHERE based_on_measurement_id IS NOT NULL")}
    groups = c.execute("""SELECT GROUP_CONCAT(measurement_id, '|') FROM measurement WHERE sample_id IS NOT NULL AND aggregate_id IS NULL
                          GROUP BY sample_id, variable_code, COALESCE(variable_as_given,''), COALESCE(source_locator,''),
                                   COALESCE(statistic,''), COALESCE(value_as_given,''), source_id, COALESCE(lab_sample_code,''),
                                   COALESCE(replicate_group,'') HAVING COUNT(*) > 1""").fetchall()
    drop, by_src = [], Counter()
    for (ids,) in groups:
        lst = sorted(ids.split("|"), key=lambda x: (x not in keep_ids, x))
        drop.extend(lst[1:])
    for i in range(0, len(drop), 500):
        ch = drop[i:i + 500]
        for src, n in c.execute(f"SELECT source_id, COUNT(*) FROM measurement WHERE measurement_id IN ({','.join('?' * len(ch))}) GROUP BY 1", ch):
            by_src[src] += n
        c.execute(f"DELETE FROM measurement WHERE measurement_id IN ({','.join('?' * len(ch))})", ch)
    out["dedupe"] = {"rows_deleted": len(drop), "groups": len(groups), "top_sources": by_src.most_common(15)}


def delta_swap(c, out):
    pairs = defaultdict(dict)
    for mid, s, var, x, qn in c.execute("SELECT measurement_id, sample_id, variable_code, value_norm, qc_note FROM measurement "
                                        "WHERE variable_code IN ('d18o_water','d2h_water') AND value_norm IS NOT NULL AND sample_id IS NOT NULL"):
        pairs[s].setdefault(var, (mid, x, qn))
    n, by_src = 0, Counter()
    for s, d in pairs.items():
        if "d18o_water" in d and "d2h_water" in d:
            (m18, o18, q18), (m2, h2, q2) = d["d18o_water"], d["d2h_water"]
            if marked(q18, "delta_swap") or not (o18 < -60 and h2 > -60):
                continue
            dex_now, dex_swapped = h2 - 8 * o18, o18 - 8 * h2
            if abs(dex_swapped) >= abs(dex_now):
                continue
            why = (f"source gives d18O {o18:g} and dD {h2:g}: the columns are exchanged (d-excess {dex_swapped:.1f} when swapped, "
                   f"{dex_now:.1f} as given)")
            c.execute("UPDATE measurement SET variable_code = 'd2h_water', qc_note = ? WHERE measurement_id = ?", (note_add(q18, "delta_swap", why), m18))
            c.execute("UPDATE measurement SET variable_code = 'd18o_water', qc_note = ? WHERE measurement_id = ?", (note_add(q2, "delta_swap", why), m2))
            n += 1
            by_src[c.execute("SELECT source_id FROM measurement WHERE measurement_id = ?", (m18,)).fetchone()[0]] += 1
    out["delta_swap"] = {"samples": n, "by_source": dict(by_src)}


# Column headers printed wrong by the source, checked against the source's own derived column (2026-10-22). PANGAEA 979907 (Eletsky
# palsa mire, Vasil'chuk et al. 2025): 'δ18O max' is printed twice and the dD block is shifted by one header. The 2nd 'δ18O max'
# holds dD min, 'δD' dD mean, 'δD mean' dD max: d-excess mean = dD mean - 8 x d18O mean only with that reading (14.0 for Palsa 1).
# (source, source_locator, variable as stored, statistic as stored) -> (variable, statistic)
COLUMN_RELABEL = {
    ("src:pangaea:979907", 'column "δ18O max [‰ SMOW]" #2', "d18o_water", "max"): ("d2h_water", "min"),
    ("src:pangaea:979907", 'column "δD [‰ SMOW]"', "d2h_water", "value"): ("d2h_water", "mean"),
    ("src:pangaea:979907", 'column "δD mean [‰ SMOW]"', "d2h_water", "mean"): ("d2h_water", "max"),
}


# Ice-content basis decided by the authors from the source's own wording (round 5, 2026-10-27): PANGAEA 963953 (Barentsburg) calls its
# 'Grav ice cont' an absolute ice content but defines it per dry weight. (source, source_locator, variable as stored) -> variable, why
BASIS_RELABEL = {
    ("src:pangaea:963953", 'column "Grav ice cont [%]"', "ice_content_gravimetric_wet"):
        ("ice_content_gravimetric", "the source defines this ice content per dry weight (PI decision 2026-10-27): dry basis"),
}


# Units the source printed wrong, checked against the source's own columns (verification round 3, 2026-10-23): Wetterich ground-ice
# hydrochemistry headed 'Mn [mg/l]' and 'Sr2+ [mg/l]' holds µg/l - Mn 40-376 'mg/l' in ice of EC 40-65 µS/cm is impossible (the
# cation sum is ~13 mg/l), and Sr2+ shares the '<20.0' detection limit of the µg/l metals (Ba2+, Al, Fe). 919457 prints its own
# Sr2+ in µg/l next to Mn 190-3790 'mg/l'. (source, source_locator) -> factor on the normalised value, why
UNIT_RELABEL = {
    **{(f"src:pangaea:{i}", 'column "Mn [mg/l]"'): (0.001, "Mn printed as mg/l is µg/l (impossible against EC and the cation sum)")
       for i in (884360, 884361, 884362, 919457)},
    **{(f"src:pangaea:{i}", 'column "Sr2+ [mg/l]"'): (0.001, "Sr2+ printed as mg/l is µg/l (detection limit <20.0 of the µg/l metals)")
       for i in (884360, 884361, 884362)},
}


def unit_relabel(c, out):
    n = Counter()
    for (src, loc), (f, why) in UNIT_RELABEL.items():
        for mid, qn in c.execute("SELECT measurement_id, qc_note FROM measurement WHERE source_id = ? AND source_locator = ?",
                                 (src, loc)).fetchall():
            if marked(qn, "unit_relabel"):
                continue
            c.execute("UPDATE measurement SET value_norm = value_norm * ?, value_low_norm = value_low_norm * ?, "
                      "value_high_norm = value_high_norm * ?, qc_note = ? WHERE measurement_id = ?",    # detection_limit stays as printed
                      (f, f, f, note_add(qn, "unit_relabel", f"{why}: normalised value x{f}"), mid))
            n[src] += 1
    out["unit_relabel"] = dict(n)


def column_relabel(c, out):
    n = Counter()
    for (src, loc, var, st), (nvar, nst) in COLUMN_RELABEL.items():
        for mid, qn in c.execute("SELECT measurement_id, qc_note FROM measurement WHERE source_id = ? AND source_locator = ? AND "
                                 "variable_code = ? AND statistic = ?", (src, loc, var, st)).fetchall():
            if marked(qn, "column_relabel"):
                continue
            c.execute("UPDATE measurement SET variable_code = ?, statistic = ?, qc_note = ? WHERE measurement_id = ?",
                      (nvar, nst, note_add(qn, "column_relabel", f"{loc} is {nvar} {nst}: the source's headers are shifted (its d-excess "
                                                               f"column agrees only with this reading)"), mid))
            n[src] += 1
    out["column_relabel"] = dict(n)
    n = Counter()
    for (src, loc, var), (nvar, why) in BASIS_RELABEL.items():
        for mid, qn in c.execute("SELECT measurement_id, qc_note FROM measurement WHERE source_id = ? AND source_locator = ? AND "
                                 "variable_code = ?", (src, loc, var)).fetchall():
            if marked(qn, "basis_relabel"):
                continue
            c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?",
                      (nvar, note_add(qn, "basis_relabel", f"was {var}: {why}"), mid))
            n[src] += 1
    out["basis_relabel"] = dict(n)


def fraction_pct(c, out):
    fr = defaultdict(dict)
    ph = ",".join("?" * len(FRACTIONS))
    for mid, s, var, x, unit, qn in c.execute(f"SELECT measurement_id, sample_id, variable_code, value_norm, unit_as_given, qc_note FROM measurement "
                                             f"WHERE variable_code IN ({ph}) AND value_norm IS NOT NULL AND sample_id IS NOT NULL", FRACTIONS):
        fr[s].setdefault(var, (mid, x, unit, qn))
    n, by_src = 0, Counter()
    for s, d in fr.items():
        main = [d[v] for v in ("sand_fraction", "silt_fraction", "clay_fraction") if v in d]
        if len(main) < 3:
            continue
        # sand + silt + clay only: gravel is often a share of the whole soil while the other three are shares of the < 2 mm part
        tot = sum(x[1] for x in main)
        units = {x[2] for x in d.values()}
        if 0.9 <= tot <= 1.1 and units <= {"%", "wt%", "% dry weight", None, ""} and not any(marked(x[3], "fraction_pct") for x in d.values()):
            for mid, x, unit, qn in d.values():
                c.execute("UPDATE measurement SET value_norm = value_norm * 100, qc_note = ? WHERE measurement_id = ?",
                          (note_add(qn, "fraction_pct", f"grain-size classes of this sample sum to {tot:.3f} under a percent header: fractions, x100"), mid))
            n += 1
            by_src[c.execute("SELECT source_id FROM measurement WHERE measurement_id = ?", (main[0][0],)).fetchone()[0]] += 1
        # sums above 100 % are flagged by impossible (grain_sums), with a rounding tolerance (source-complete review, 2026-10-27; was > 110 % here)
    out["fraction_pct"] = {"samples_scaled": n, "by_source": dict(by_src)}


def zero_density(c, out):
    ph = ",".join("?" * len(DENSITIES))
    rows = c.execute(f"SELECT measurement_id, qc_note FROM measurement WHERE variable_code IN ({ph}) AND value_num = 0", DENSITIES).fetchall()
    for mid, qn in rows:
        if marked(qn, "zero_density"):
            continue
        c.execute("UPDATE measurement SET value_num = NULL, value_norm = NULL, value_text = COALESCE(value_text, value_as_given), qc_note = ? "
                  "WHERE measurement_id = ?", (note_add(qn, "zero_density", "a bulk density of 0 is a blank in the source: no value"), mid))
    out["zero_density"] = len(rows)


def latlon_swap(c, out):
    n = Counter()
    for src, why in SOURCE_LATLON_SWAP.items():
        sfs = {r[0] for r in c.execute("SELECT DISTINCT COALESCE(s.sf_id, m.sf_id) FROM measurement m LEFT JOIN sample s ON s.sample_id = m.sample_id "
                                       "WHERE m.source_id = ?", (src,))} | {r[0] for r in c.execute(
                                       "SELECT entity_id FROM occurrence WHERE source_id = ? AND entity_kind = 'sampling_feature'", (src,))}
        sfs.discard(None)
        sites = set()
        for sf in sfs:
            r = c.execute("SELECT lat, lon, note, site_id FROM sampling_feature WHERE sf_id = ?", (sf,)).fetchone()
            if not r:
                continue
            lat, lon, note, site = r
            sites.add(site)
            if marked(note, "latlon_swap") or lat is None:
                continue
            c.execute("UPDATE sampling_feature SET lat = ?, lon = ?, geom = ?, note = ? WHERE sf_id = ?",
                      (lon, lat, gpkg.point_blob(lat, lon), note_add(note, "latlon_swap", why), sf))
            n["sampling_features"] += 1
        for site in sites:
            r = c.execute("SELECT lat, lon, note FROM site WHERE site_id = ?", (site,)).fetchone()
            if not r or marked(r[2], "latlon_swap") or r[0] is None:
                continue
            c.execute("UPDATE site SET lat = ?, lon = ?, geom = ?, note = ? WHERE site_id = ?",
                      (r[1], r[0], gpkg.point_blob(r[0], r[1]), note_add(r[2], "latlon_swap", why), site))
            n["sites"] += 1
    out["latlon_swap"] = dict(n)


def site_coords(c, out):
    """hpc/site_coordinate_corrections.csv (and hpc/literature_site_corrections.csv when present): a position stated by the source
    itself replaces a published one that is wrong (a typo, an area coordinate, a station instead of the outcrop). Rows with
    apply != yes (gazetteer positions, inferred typos) wait for the authors. coords_as_given keeps what the source printed."""
    import csv
    import re
    files = [ROOT / "hpc" / "site_coordinate_corrections.csv", ROOT / "hpc" / "literature_site_corrections_applied.csv"]
    n = Counter()
    for f in files:
        if not f.exists():
            continue
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if (r.get("apply") or "").strip().lower() != "yes":
                n["waiting_for_pi"] += 1
                continue
            rx = re.compile(r["site_name_regex"])
            lat, lon, unc = float(r["new_lat"]), float(r["new_lon"]), float(r["new_unc_m"])
            sites = {sid for sid, name in c.execute(
                """SELECT DISTINCT st.site_id, st.name FROM site st WHERE st.site_id IN (
                     SELECT f.site_id FROM sampling_feature f JOIN sample s ON s.sf_id = f.sf_id JOIN occurrence o ON o.entity_id = s.sample_id
                     WHERE o.source_id = ? UNION SELECT entity_id FROM occurrence WHERE entity_kind = 'site' AND source_id = ?
                     UNION SELECT f.site_id FROM sampling_feature f JOIN occurrence o ON o.entity_id = f.sf_id WHERE o.source_id = ?)""",
                (r["source_id"],) * 3) if rx.fullmatch(name or "")}
            why = f"position from the source: {r['evidence']}"[:500]
            for sid in sites:
                old = c.execute("SELECT lat, lon, note FROM site WHERE site_id = ?", (sid,)).fetchone()
                if marked(old[2], "site_coords"):
                    continue
                c.execute("UPDATE site SET lat = ?, lon = ?, geom = ?, location_uncertainty_m = ?, uncertainty_basis = ?, note = ? WHERE site_id = ?",
                          (lat, lon, gpkg.point_blob(lon, lat), unc, "stated_by_source", note_add(old[2], "site_coords",
                           f"was {old[0]}, {old[1]}; {why}"), sid))
                for sf, flat, flon, fnote in c.execute("SELECT sf_id, lat, lon, note FROM sampling_feature WHERE site_id = ?", (sid,)).fetchall():
                    if marked(fnote, "site_coords") or flat is None or abs(flat - old[0]) > 1e-6 or abs(flon - old[1]) > 1e-6:
                        continue
                    c.execute("UPDATE sampling_feature SET lat = ?, lon = ?, geom = ?, location_uncertainty_m = ?, note = ? WHERE sf_id = ?",
                              (lat, lon, gpkg.point_blob(lon, lat), unc, note_add(fnote, "site_coords", f"was {flat}, {flon}; {why}"), sf))
                    n["sampling_features"] += 1
                n["sites"] += 1
            if not sites:
                n["rows_matching_no_site"] += 1
    out["site_coords"] = dict(n)


# Sites whose data rows and event header disagree and neither is shown wrong by the source (verification round 3, 2026-10-23): the row
# position is kept, its radius widened to reach the header point. (source, site name) -> header lat, lon. Treat et al. 863695.
HEADER_DISAGREES = {("src:pangaea:863695", n): ll for n, ll in {
    "Tiksi": (71.6, 128.89), "McClintock": (57.896, -94.188), "Herchmer": (57.355, -94.172), "Joey_Lake": (55.46, -98.16),
    "Martin_River": (61.86, -121.0), "ZOL-1973-8": (65.27, -125.5), "Sasapimakwananistik": (55.33, -77.67),
    "Ortino_peat_pl": (68.0, 54.0), "TC-01": (61.32, -129.6)}.items()}


def site_widen(c, out):
    n = 0
    for (src, name), (hl, ho) in HEADER_DISAGREES.items():
        for sid, la, lo, unc, note in c.execute(
                """SELECT DISTINCT st.site_id, st.lat, st.lon, st.location_uncertainty_m, st.note FROM site st
                   JOIN sampling_feature f ON f.site_id = st.site_id JOIN sample s ON s.sf_id = f.sf_id
                   JOIN occurrence o ON o.entity_id = s.sample_id AND o.entity_kind = 'sample'
                   WHERE o.source_id = ? AND st.name = ?""", (src, name)).fetchall():
            if marked(note, "site_widen") or la is None:
                continue
            p = math.pi / 180
            d = 2 * 6371000 * math.asin(math.sqrt(math.sin((hl - la) * p / 2) ** 2 + math.cos(la * p) * math.cos(hl * p) *
                                                  math.sin((ho - lo) * p / 2) ** 2))
            if d <= (unc or 0):
                continue
            new = round(d + 1000, 0)
            c.execute("UPDATE site SET location_uncertainty_m = ?, note = ? WHERE site_id = ?",
                      (new, note_add(note, "site_widen", f"data rows give {la}, {lo}, the event header {hl}, {ho} ({d / 1000:.1f} km): "
                                                         f"position kept, radius widened to {new:.0f} m"), sid))
            c.execute("UPDATE sampling_feature SET location_uncertainty_m = MAX(COALESCE(location_uncertainty_m, 0), ?) WHERE site_id = ?",
                      (new, sid))
            n += 1
    out["site_widen"] = {"header_disagrees": n, **row_points(c)}


ROW_POINT_MAX_M = 5000


def _dist_m(la1, lo1, la2, lo2):
    p = math.pi / 180
    return 2 * 6371000 * math.asin(math.sqrt(math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) *
                                             math.sin((lo2 - lo1) * p / 2) ** 2))


def row_points(c):
    """Audit R4 (pangaea_019), 2026-10-24: data rows that print their own position (occurrence lat/lon as given) further from the
    stored feature point than its radius: 968906 LD98-D10 rows lie 327 m from the event header that another dataset put first
    (radius 10 m), 936570 rows ~2.4 km. The point is kept and the radius of the feature (and of its site, when the site point is the
    same) widened to reach the farthest row point. Beyond ROW_POINT_MAX_M the two positions are not one place: listed, not changed."""
    far = defaultdict(lambda: (0.0, None))
    for src, la, lo, sf, fla, flo, unc in c.execute(
            """SELECT o.source_id, o.lat_as_given, o.lon_as_given, f.sf_id, f.lat, f.lon, f.location_uncertainty_m
               FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id JOIN sampling_feature f ON f.sf_id = s.sf_id
               WHERE o.entity_kind = 'sample' AND o.lat_as_given IS NOT NULL AND o.lon_as_given IS NOT NULL AND f.lat IS NOT NULL"""):
        try:
            la, lo = float(str(la).replace(",", ".")), float(str(lo).replace(",", "."))
        except ValueError:
            continue
        if not (-90 <= la <= 90 and -180 <= lo <= 360):
            continue
        d = _dist_m(fla, flo, la, lo)
        if d > (unc or 0) and d > far[sf][0]:
            far[sf] = (d, (src, la, lo))
    n, by_src, listed = Counter(), Counter(), []
    for sf, (d, (src, la, lo)) in far.items():
        fla, flo, unc, note, site = c.execute("SELECT lat, lon, location_uncertainty_m, note, site_id FROM sampling_feature WHERE sf_id = ?",
                                              (sf,)).fetchone()
        if marked(note, "site_widen"):
            continue
        if d > ROW_POINT_MAX_M:
            listed.append((src, sf, round(d)))
            continue
        new = float(math.ceil((d + 50) / 10) * 10)
        why = (f"rows of {src} give {la}, {lo}, {d:.0f} m from the feature point {fla}, {flo} (radius {unc or 0:g} m): "
               f"point kept, radius widened to {new:.0f} m")
        c.execute("UPDATE sampling_feature SET location_uncertainty_m = ?, note = ? WHERE sf_id = ?", (new, note_add(note, "site_widen", why), sf))
        n["sampling_features"] += 1
        by_src[src] += 1
        st = c.execute("SELECT lat, lon, location_uncertainty_m, note FROM site WHERE site_id = ?", (site,)).fetchone()
        if st and st[0] is not None and abs(st[0] - fla) < 1e-9 and abs(st[1] - flo) < 1e-9 and (st[2] or 0) < new:
            c.execute("UPDATE site SET location_uncertainty_m = ?, note = ? WHERE site_id = ?", (new, note_add(st[3], "site_widen", why), site))
            n["sites"] += 1
    return {"row_points": {**n, "by_source": dict(by_src.most_common(25))}, "row_points_beyond_5km_not_changed": len(listed),
            "row_points_beyond_5km_examples": sorted(listed, key=lambda x: -x[2])[:20]}


AGE_VARS = ("radiocarbon_age", "calibrated_age", "osl_age", "irsl_age", "u_th_age", "pb210_age", "age_unspecified",
            "radiocarbon_age_error")
THOUSANDS = re.compile(r"^\s*\d{1,3}(,\d{3})+(?!\d)")


def thousands_ages(c, out):
    """An age printed with a thousands comma ('38,348', '27,914 ± 98') that a loader read as a decimal comma (38.348): an age in years
    below 1000 that carries a comma group in its printed value is multiplied by 1000 (round 2, R2-62: Grinter 2018, Murton 2021)."""
    n = 0
    ph = ",".join("?" * len(AGE_VARS))
    for mid, vag, num, vn, qn in c.execute(f"SELECT measurement_id, value_as_given, value_num, value_norm, qc_note FROM measurement "
                                           f"WHERE variable_code IN ({ph}) AND value_norm IS NOT NULL AND value_norm < 1000",
                                           AGE_VARS).fetchall():
        if marked(qn, "thousands_ages") or not THOUSANDS.match(str(vag or "")):
            continue
        c.execute("UPDATE measurement SET value_num = value_num * 1000, value_norm = value_norm * 1000, qc_note = ? WHERE measurement_id = ?",
                  (note_add(qn, "thousands_ages", f"'{vag}' is a thousands comma, not a decimal comma: x1000"), mid))
        n += 1
    out["thousands_ages"] = n


# published positions whose longitude sign is wrong, checked against the place the source names (round 2, R2-110):
# PermHg (Zenodo 18483492), Osterwalder_2017 rows: Degerö mire, SWEDEN, printed at 64.18 N -19.55 (south Iceland); Degerö is at +19.55
LON_SIGN = [("src:zenodo:18483492", (64.0, 64.4), (-19.7, -19.4), "PermHg Osterwalder_2017: Degerö mire (Sweden) printed with a west longitude"),
            ("src:pangaea:939395", (71.2, 71.4), (156.5, 156.9), "Vasil'chuk 2022 PANGAEA 939395: Barrow_1 (Barrow, Alaska) printed with an "
                                                                 "east longitude")]


def lon_sign(c, out):
    n = Counter()
    for src, (la0, la1), (lo0, lo1), why in LON_SIGN:
        sfs = {r[0] for r in c.execute("SELECT DISTINCT s.sf_id FROM occurrence o JOIN sample s ON s.sample_id = o.entity_id "
                                       "WHERE o.source_id = ? AND o.entity_kind = 'sample'", (src,))}
        for sf in sfs:
            r = c.execute("SELECT lat, lon, note, site_id FROM sampling_feature WHERE sf_id = ?", (sf,)).fetchone()
            if not r or r[0] is None or not (la0 <= r[0] <= la1 and lo0 <= r[1] <= lo1) or marked(r[2], "lon_sign"):
                continue
            c.execute("UPDATE sampling_feature SET lon = ?, geom = ?, note = ? WHERE sf_id = ?",
                      (-r[1], gpkg.point_blob(-r[1], r[0]), note_add(r[2], "lon_sign", why), sf))
            n["sampling_features"] += 1
            st = c.execute("SELECT lat, lon, note FROM site WHERE site_id = ?", (r[3],)).fetchone()
            if st and st[1] is not None and lo0 <= st[1] <= lo1 and not marked(st[2], "lon_sign"):
                c.execute("UPDATE site SET lon = ?, geom = ?, note = ? WHERE site_id = ?",
                          (-st[1], gpkg.point_blob(-st[1], st[0]), note_add(st[2], "lon_sign", why), r[3]))
                n["sites"] += 1
    out["lon_sign"] = dict(n)


NODATA_CODES = (9999.0, 99999.0, -9999.0, -99999.0)


def nodata_codes(c, out):
    """(source-complete review, 2026-10-27, repository_003 / repository_008) No-data codes stored as values: the Alaska soils database prints 9999 as the
    surface elevation of 148 site rows (ElevEllip_m), 9999 as DepthTop_cm of 6 strata and 99999 as the AgeError of infinite ages. A
    surface elevation, a position end or an error of exactly 9999 / 99999 / -9999 / -99999 (in the unit as stored) is no value: it is
    emptied, the verbatim print stays in occurrence (elevation_as_given) or value_as_given, and the note says what was done. A
    position with no number left is removed, and the note of its sample (or interval) says so. Only these exact values are touched."""
    n = Counter()
    ph = ",".join("?" * len(NODATA_CODES))
    for sf, z, note in c.execute(f"SELECT sf_id, surface_elevation_m, note FROM sampling_feature WHERE surface_elevation_m IN ({ph})",
                                 NODATA_CODES).fetchall():
        c.execute("UPDATE sampling_feature SET surface_elevation_m = NULL, note = ? WHERE sf_id = ?",
                  (note_add(note, "nodata_codes", f"surface elevation {z:g} is the source's no-data code: no value"), sf))
        n["surface_elevation"] += 1
    for pid, smp, iv, axis, unit, v, top, bot in c.execute(
            f"SELECT position_id, sample_id, interval_id, axis, unit, value, top, bottom FROM position "
            f"WHERE value IN ({ph}) OR top IN ({ph}) OR bottom IN ({ph})", NODATA_CODES * 3).fetchall():
        keep = [None if x in NODATA_CODES else x for x in (v, top, bot)]
        codes = ", ".join(f"{k} {x:g}" for k, x in zip(("value", "top", "bottom"), (v, top, bot)) if x in NODATA_CODES)
        tbl, key, eid = ("sample", "sample_id", smp) if smp else ("interval", "interval_id", iv)
        enote = c.execute(f"SELECT note FROM {tbl} WHERE {key} = ?", (eid,)).fetchone()
        why = f"{axis} {codes} {unit} is the source's no-data code"
        if all(x is None for x in keep):
            c.execute("DELETE FROM position WHERE position_id = ?", (pid,))
            n["positions_removed"] += 1
            why += ": position removed"
        else:
            c.execute("UPDATE position SET value = ?, top = ?, bottom = ? WHERE position_id = ?", (*keep, pid))
            n["position_ends_emptied"] += 1
            why += ": that end emptied"
        if enote is not None:
            c.execute(f"UPDATE {tbl} SET note = ? WHERE {key} = ?", (note_add(enote[0], "nodata_codes", why), eid))
    for mid, var, vag, qn in c.execute(f"SELECT measurement_id, variable_code, value_as_given, qc_note FROM measurement WHERE value_num IN ({ph}) "
                                       f"AND (variable_code LIKE '%\\_error' ESCAPE '\\' OR variable_code IN ('surface_elevation', 'elevation', "
                                       f"'depth', 'sample_depth'))", NODATA_CODES).fetchall():
        if marked(qn, "nodata_codes"):
            continue
        c.execute("UPDATE measurement SET value_num = NULL, value_norm = NULL, value_low_norm = NULL, value_high_norm = NULL, "
                  "value_text = COALESCE(value_text, value_as_given), qc_note = ? WHERE measurement_id = ?",
                  (note_add(qn, "nodata_codes", f"'{vag}' is the source's no-data code: no value"), mid))
        n[f"measurement {var}"] += 1
    for mid, u, qn in c.execute(f"SELECT measurement_id, uncertainty, qc_note FROM measurement WHERE uncertainty IN ({ph})",
                                NODATA_CODES).fetchall():
        c.execute("UPDATE measurement SET uncertainty = NULL, uncertainty_kind = NULL, qc_note = ? WHERE measurement_id = ?",
                  (note_add(qn, "nodata_codes", f"uncertainty {u:g} is the source's no-data code: no uncertainty"), mid))
        n["measurement uncertainty"] += 1
    out["nodata_codes"] = dict(n)


# (source-complete review, 2026-10-27) plausibility rules of impossible. Organic C cannot exceed ~58 % (pure organic matter); a value above 60 % is an error.
C_MAX_PCT = 60.0
OC_VARS = ("total_organic_carbon", "organic_carbon_from_loi")
CARBON_VARS = OC_VARS + ("total_carbon",)
LOI_VARS = ("loss_on_ignition", "organic_matter_content")
RATIO_ALL = RATIO_CODES + ("tc_tn_ratio_mass", "cn_ratio_unspecified")
CN_MIN = 3.0                 # C/N below 3 does not occur in soil organic matter (C/N of protein ~3.2)
CN_MIN_C_PCT = 1.0           # computed C/N is tested from 1 % C upwards: below, printed decimals and fixed NH4 make the ratio unreliable
TN_MIN_PCT = 0.1             # TN above C is tested from 0.1 % TN upwards (below: detection-limit noise)
TOC_TC_REL, TOC_TC_ABS = 0.10, 0.05   # TOC and TC come from two analyses: TOC up to 10 % (at least 0.05 % C) above TC is their
                                      # reproducibility, not an error (SC measurement: 1017 of 1448 TOC > TC pairs lie within 10 %)
WET_BASIS = ("ice_content_gravimetric_wet", "water_content_gravimetric_wet")
GRAIN_SETS = (("sand_fraction", "silt_fraction", "clay_fraction"),                         # fine-earth or whole-sample classes
              ("gravel_fraction_uscs", "sand_fraction_uscs", "fines_fraction_uscs"))       # USCS classes of the whole sample
NONNEG_VARS = ("element_concentration", "element_concentration_dissolved", "total_inorganic_carbon", "total_carbon",
               "total_organic_carbon", "total_nitrogen", "total_sulfur", "calcium_carbonate", "organic_matter_content",
               "loss_on_ignition", "ca", "mg", "na", "k", "cl", "so4", "no3", "nh4", "po4", "hco3", "co3", "br", "f", "si_dissolved",
               "doc_concentration", "dic", "hg_total")
CONC_UNITS = ("g_per_kg", "mg_per_g", "ug_per_g", "ng_per_g", "mg_per_L", "ug_per_L")
LEVEL_STATS = ("value", "mean", "median", "min", "max", "mode")
WET_DENSITY_MAX = 2.7        # (verification round 6, 2026-10-29) g/cm3: a wet density DBD / (1 - w_wet) above this is impossible (grains 2.65, water 1.0)


def half_unit(vag, num, norm):
    """Rounding half-width of a printed value in the normalised unit: '0.45' -> 0.005 (x value_norm / value_num). Zeros that pad the
    decimals are not precision ('48.00' -> 0.5: the Alaska soils database prints integer grain sizes as '48.00')."""
    m = re.search(r"\d+(?:[.,](\d+))?", str(vag or ""))
    if not m:
        return 0.0
    h = 0.5 * 10 ** -len((m.group(1) or "").rstrip("0"))
    return h * abs(norm / num) if num and norm is not None else h


def impossible(c, out):
    n = Counter()

    def put(mid, text):
        key = text.split(":")[0]
        qn = c.execute("SELECT qc_note FROM measurement WHERE measurement_id = ?", (mid,)).fetchone()[0]
        if f"[audit-fix:impossible] {key}" in (qn or ""):
            return                                         # this rule already ran on the row; another rule's flag does not stop it
        c.execute("UPDATE measurement SET qc_flag = 'questionable', qc_note = ? WHERE measurement_id = ?", (note_add(qn, "impossible", text), mid))
        n[key] += 1

    def flag(sql, args, text):
        for mid, x in [r[:2] for r in c.execute(sql, args).fetchall()]:
            put(mid, text.format(x=x))
    flag("SELECT measurement_id, value_norm, qc_note FROM measurement WHERE variable_code IN "
         "('ice_content_volumetric','water_content_volumetric','excess_ice_content','visible_ice_content') AND value_norm > 100.5", (),
         "volume share above 100 %: {x:g} % as given")
    flag("SELECT measurement_id, value_norm, qc_note FROM measurement WHERE variable_code = 'dry_bulk_density' AND value_norm > 2.65", (),
         "dry bulk density above particle density: {x:g} g/cm3 as given")
    flag("""SELECT m.measurement_id, m.value_norm, m.qc_note FROM measurement m WHERE m.variable_code = 'd18o_water' AND m.value_norm < -60
            AND NOT EXISTS (SELECT 1 FROM measurement o WHERE o.sample_id = m.sample_id AND o.variable_code = 'd2h_water')""", (),
         "d18O of water below -60 permil with no dD on the sample: probably a dD value ({x:g} as given)")
    # (source-complete review, 2026-10-27, repository_003 / pangaea_004 / pangaea_011 / pangaea_001 / pangaea_013) the rules below
    st = ",".join("?" * len(LEVEL_STATS))
    flag(f"SELECT measurement_id, value_norm FROM measurement WHERE variable_code IN ({','.join('?' * len(CARBON_VARS))}) "
         f"AND unit_norm = 'percent' AND value_norm > ? AND COALESCE(statistic, 'value') IN ({st})", (*CARBON_VARS, C_MAX_PCT, *LEVEL_STATS),
         "carbon above 60 %: {x:g} % as given; organic matter is at most ~58 % C")
    flag(f"SELECT measurement_id, value_norm FROM measurement WHERE variable_code IN ({','.join('?' * len(WET_BASIS))}) AND value_norm > 100.5 "
         f"AND COALESCE(unit_norm, 'percent') = 'percent'", WET_BASIS,
         "wet-basis ice or water content above 100 %: {x:g} % as given; a share of the wet mass cannot exceed it")
    # (R6 2026-10-29, batch 24 pangaea_006) loss on ignition is a share of the dry mass (2026-10-28 database: Palmtag 38, PANGAEA 741092 2,
    # 928554 2 rows above 100.5 %)
    flag("SELECT measurement_id, value_norm FROM measurement WHERE variable_code = 'loss_on_ignition' AND value_norm > 100.5 "
         "AND COALESCE(unit_norm, 'percent') = 'percent'", (),
         "loss on ignition above 100 %: {x:g} % as given; a share of the dry mass cannot exceed it")
    # (R6 2026-10-29, batch 22 per_source_738) one grain-size class cannot hold more than the whole sample, whatever the class scheme
    # (2026-10-28 database: PANGAEA 883538 1081 'Size fraction' rows up to 35077 %, ADC A2VM42Z20 gravel 42668 %)
    gv = tuple(dict.fromkeys(v for s in GRAIN_SETS for v in s)) + ("gravel_fraction", "grain_size_class_fraction")
    flag(f"SELECT measurement_id, value_norm FROM measurement WHERE variable_code IN ({','.join('?' * len(gv))}) AND value_norm > 100.5 "
         f"AND COALESCE(unit_norm, 'percent') = 'percent'", gv,
         "grain-size class above 100 %: {x:g} % as given; one class cannot exceed the whole sample")
    # (R6 2026-10-29, 968906 Zackenberg, 24 samples) dry bulk density and wet-basis water content of one sample give its wet density
    # DBD / (1 - w_wet): above WET_DENSITY_MAX (denser than mineral grains with no pore) the pair cannot both be right. Both rows flagged,
    # values kept; tested on the smallest of each (2026-10-28 database: 968906 24, Palmtag 75, PANGAEA 832973 2 samples)
    pair = defaultdict(lambda: defaultdict(list))
    for mid, smp, src, var, x in c.execute(
            f"""SELECT measurement_id, sample_id, source_id, variable_code, value_norm FROM measurement
                WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND value_norm IS NOT NULL AND COALESCE(censoring, 'none') IN ('none', 'approx')
                AND COALESCE(statistic, 'value') IN ('value', 'mean', 'median') AND (variable_code = 'dry_bulk_density'
                OR (variable_code = 'water_content_gravimetric_wet' AND COALESCE(unit_norm, 'percent') = 'percent'))""").fetchall():
        pair[(smp, src)][var].append((mid, x))
    for d in pair.values():
        rho, w = d.get("dry_bulk_density"), d.get("water_content_gravimetric_wet")
        if not rho or not w:
            continue
        r0, w0 = min(x for _, x in rho), min(x for _, x in w)
        if r0 > 0 and 0 <= w0 < 100 and r0 / (1 - w0 / 100) > WET_DENSITY_MAX:
            for mid, _ in rho + w:
                put(mid, f"wet density above {WET_DENSITY_MAX:g} g/cm3: dry bulk density {r0:g} g/cm3 / (1 - water {w0:g} % of the wet mass) "
                         f"= {r0 / (1 - w0 / 100):.2f} g/cm3; the density or the water content is wrong")
    flag(f"SELECT measurement_id, value_norm FROM measurement WHERE value_norm < 0 AND COALESCE(censoring, 'none') IN ('none', 'approx') "
         f"AND COALESCE(statistic, 'value') IN ({st}) AND (variable_code IN ({','.join('?' * len(NONNEG_VARS))}) "
         f"OR unit_norm IN ({','.join('?' * len(CONC_UNITS))}))", (*LEVEL_STATS, *NONNEG_VARS, *CONC_UNITS),
         "negative concentration: {x:g} as given (an instrument or calculation artefact, below detection)")
    for mid, x, qn in c.execute(f"SELECT measurement_id, value_norm, qc_note FROM measurement WHERE variable_code IN ({','.join('?' * len(RATIO_ALL))}) "
                                f"AND value_norm IS NOT NULL AND value_norm < ? AND COALESCE(statistic, 'value') IN ({st})",
                                (*RATIO_ALL, CN_MIN, *LEVEL_STATS)).fetchall():
        if x == 0:                                         # (critique 2026-11-04) a printed 0 is a blank, not a ratio: out of the analysis layer
            put(mid, "C/N of 0: a blank cell, not a ratio")
        elif not marked(qn, "cn_inverted"):                # an N/C printed as C/N is flagged by cn_basis already
            put(mid, f"C/N below 3: {x:g} as given; soil organic matter does not reach so low a ratio")
    # per sample and source: carbon, nitrogen, LOI / organic matter, TIC
    grp = defaultdict(lambda: defaultdict(list))
    for mid, smp, src, var, x, num, vag in c.execute(
            f"""SELECT measurement_id, sample_id, source_id, variable_code, value_norm, value_num, value_as_given FROM measurement
                WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND value_norm IS NOT NULL AND unit_norm = 'percent'
                AND COALESCE(censoring, 'none') IN ('none', 'approx') AND COALESCE(statistic, 'value') IN ('value', 'mean', 'median')
                AND variable_code IN ('total_organic_carbon', 'total_carbon', 'total_nitrogen', 'total_inorganic_carbon',
                                      'loss_on_ignition', 'organic_matter_content') AND NOT {LOI_950.replace('m.', '')}"""):
        grp[(smp, src)][var].append((mid, x, half_unit(vag, num, x)))
    for d in grp.values():
        toc, tc, tn, tic = d.get("total_organic_carbon"), d.get("total_carbon"), d.get("total_nitrogen"), d.get("total_inorganic_carbon")
        cc, cname = (toc, "TOC") if toc else (tc, "TC")
        if cc and tn and max(r[1] for r in cc) > 0:       # a carbon of 0 is a blank, not a value to compare with
            cmax = max(cc, key=lambda r: r[1])
            for mid, x, h in tn:
                if (x > cmax[1] + h + cmax[2] and x >= TN_MIN_PCT) or (x >= cmax[1] and cmax[1] >= CN_MIN_C_PCT):
                    put(mid, f"TN at or above {cname} on the same sample: TN {x:g} %, {cname} {cmax[1]:g} % as given")
                elif x > 0 and cmax[1] >= CN_MIN_C_PCT and cmax[1] / x < CN_MIN:
                    put(mid, f"C/N below 3: {cname} {cmax[1]:g} % / TN {x:g} % = {cmax[1] / x:.2f} on the same sample")
        if toc and tc and max(r[1] for r in tc) > 0:
            tmax = max(tc, key=lambda r: r[1])
            for mid, x, h in toc:
                if x > tmax[1] + h + tmax[2] + max(TOC_TC_ABS, TOC_TC_REL * tmax[1]):
                    for m2 in (mid, tmax[0]):
                        put(m2, f"TOC above TC on the same sample: TOC {x:g} %, TC {tmax[1]:g} % as given; one of the two is wrong")
        loi = [r for r in (d.get("loss_on_ignition") or d.get("organic_matter_content") or []) if r[1] > 0]   # LOI 0: a blank (PermHg)
        if loi and (toc or tc):
            lmax = max(loi, key=lambda r: r[1])
            if toc:
                rows, what = toc, "TOC"
            elif tic:
                rows, what = [(m, x - max(t[1] for t in tic), h) for m, x, h in tc], "TC - TIC"
            else:
                rows, what = tc, "TC (no TIC on the sample)"
            lname = "LOI" if d.get("loss_on_ignition") else "organic matter"
            for mid, x, h in rows:
                if x > lmax[1] + h + lmax[2]:
                    for m2 in (mid, lmax[0]):
                        put(m2, f"carbon above {lname} on the same sample: {what} {x:g} %, {lname} {lmax[1]:g} % as given; "
                                f"organic C cannot exceed the organic mass lost on ignition")
    # grain-size classes of one sample (and source) summing above 100 % beyond the rounding of the printed values
    fr = defaultdict(dict)
    allv = tuple(v for s in GRAIN_SETS for v in s)
    for mid, smp, src, var, x, num, vag in c.execute(
            f"SELECT measurement_id, sample_id, source_id, variable_code, value_norm, value_num, value_as_given FROM measurement "
            f"WHERE variable_code IN ({','.join('?' * len(allv))}) AND value_norm IS NOT NULL AND sample_id IS NOT NULL "
            f"AND COALESCE(statistic, 'value') IN ('value', 'mean') AND COALESCE(censoring, 'none') IN ('none', 'approx')", allv):
        fr[(smp, src)].setdefault(var, (mid, x, half_unit(vag, num, x)))
    for d in fr.values():
        for s in GRAIN_SETS:
            if all(v in d for v in s):
                tot, tol = sum(d[v][1] for v in s), max(0.5, sum(d[v][2] for v in s))
                if tot > 100 + tol:
                    for v in s:
                        put(d[v][0], f"grain-size classes of this sample sum above 100 %: {tot:.1f} % ({' + '.join(s)}, value as given)")
    # (R6 2026-10-29, batch 22 per_source_738: 877882 '200-63 um' 171.0, class sum 253.9 %) class fractions DERIVED from one cumulative
    # curve (is_derived) partition the sample: their sum cannot exceed 100 % beyond rounding. Classes printed by the source are not summed
    # here: sources print overlapping or summary classes beside the partition ('<0,01', 'Fraction >0.01 mm', 'Weight recovery').
    cls = defaultdict(list)
    for mid, smp, src, rg, x, num, vag in c.execute(
            "SELECT measurement_id, sample_id, source_id, COALESCE(replicate_group, ''), value_norm, value_num, value_as_given FROM measurement "
            "WHERE variable_code = 'grain_size_class_fraction' AND is_derived = 1 AND value_norm IS NOT NULL AND sample_id IS NOT NULL "
            "AND COALESCE(statistic, 'value') IN ('value', 'mean') AND COALESCE(unit_norm, 'percent') = 'percent'").fetchall():
        cls[(smp, src, rg)].append((mid, x, half_unit(vag, num, x)))
    for rows in cls.values():
        tot, tol = sum(r[1] for r in rows), max(0.5, sum(r[2] for r in rows))
        if tot > 100 + tol:
            for mid, _, _ in rows:
                put(mid, f"derived grain-size classes of this sample sum above 100 %: {tot:.1f} % over {len(rows)} classes of one cumulative curve")
    # (critique 2026-11-04, two independent reviews of release probe_20261029) bounds that no measured value can pass
    for var_sql, cond, text in BOUNDS:
        flag(f"SELECT measurement_id, value_norm FROM measurement WHERE {var_sql} AND value_norm IS NOT NULL AND {cond} "
             f"AND COALESCE(censoring, 'none') IN ('none', 'approx') AND COALESCE(statistic, 'value') IN ({st})", LEVEL_STATS, text)
    # dry-basis water or ice above DRY_BASIS_MAX: under 2 % of the mass is sediment, so the sample is ice, not the material it is coded as
    flag(f"""SELECT m.measurement_id, m.value_norm FROM measurement m JOIN sample s ON s.sample_id = m.sample_id
             WHERE m.variable_code IN ('water_content_gravimetric_dry', 'ice_content_gravimetric') AND m.value_norm > {DRY_BASIS_MAX}
             AND COALESCE(m.unit_norm, 'percent') = 'percent' AND s.material_type_code <> 'MAT_ICE'
             AND COALESCE(m.statistic, 'value') IN ({st})""", LEVEL_STATS,
         f"dry-basis water or ice content above {DRY_BASIS_MAX:g} %: {{x:g}} % as given on a sample not coded as ice; under 2 % of its "
         f"mass would be sediment (a unit or typing error, or the material is ice)")
    # derived class fractions below 0: a cumulative curve that falls between two sizes (PANGAEA 880929-880958, 20 rows)
    flag("SELECT measurement_id, value_norm FROM measurement WHERE variable_code = 'grain_size_class_fraction' AND is_derived = 1 "
         "AND value_norm < -0.5", (), "derived grain-size class below 0: {x:g} %; the source's cumulative curve decreases between two sizes")
    # a source that prints one constant for every grain density (NRCS: 2.65 g/cm3 for all 65) assumed it, it did not measure it
    for src, k in c.execute("SELECT source_id, COUNT(*) FROM measurement WHERE variable_code = 'grain_density' AND value_norm IS NOT NULL "
                            "GROUP BY source_id HAVING COUNT(*) >= 10 AND MIN(value_norm) = MAX(value_norm)").fetchall():
        flag("SELECT measurement_id, value_norm FROM measurement WHERE variable_code = 'grain_density' AND source_id = ?", (src,),
             f"grain density {{x:g}} g/cm3 on all {k} samples of the source: an assumed constant, not a measurement")
    out["impossible_flags"] = dict(n)


# (critique 2026-11-04) bounds of impossible: (variables, condition on value_norm, note). Radiocarbon: a finite 14C age beyond ~55 ka
# cannot be measured (IntCal20 ends at 55 cal ka BP); the 2.98 Ma, 129 ka and 212 ka 'radiocarbon' ages of the release were luminescence
# or typing slips. delta values: organic matter lies between about -35 and -10 permil d13C; ground ice and natural waters between about
# -60 and +10 d18O and -470 and +60 dD (Antarctic ice reaches -60 / -470). pH 0-14 by definition, 1-13 in any soil or water.
BOUNDS = (
    ("variable_code = 'radiocarbon_age'", "value_norm > 55000",
     "finite radiocarbon age above 55 ka: {x:g} yr BP; beyond the limit of the method (a luminescence age, a typing slip or a censored age printed without '>')"),
    ("variable_code = 'calibrated_age'", "value_norm > 56000",
     "calibrated age above 56 ka: {x:g} cal yr BP; the calibration curve ends at 55 ka (a unit slip, ka read as yr)"),
    ("variable_code = 'd13c_toc'", "(value_norm > -5 OR value_norm < -45)",
     "d13C of organic carbon outside -45 to -5 permil: {x:g}; organic matter does not reach it"),
    ("variable_code = 'd18o_water'", "(value_norm > 10 OR value_norm < -65)",
     "d18O of water or ice outside -65 to +10 permil: {x:g}; a dD value, a standard deviation or a slip"),
    ("variable_code = 'd2h_water'", "(value_norm > 60 OR value_norm < -500)",
     "dD of water or ice outside -500 to +60 permil: {x:g}"),
    ("variable_code IN ('ph_sediment', 'ph_water', 'ph_cacl2', 'ph_kcl', 'ph_paste')", "(value_norm < 1 OR value_norm > 13)",
     "pH outside 1-13: {x:g}; a blank or a slip"),
    ("variable_code = 'grain_size_sorting'", "value_norm > 50",
     "grain-size sorting above 50: {x:g}; no sorting index reaches it (a value of another column)"),
    # (2026-11-05) excess ice is a share of the frozen volume (wet-basis contents above 100.5 %: impossible(), WET_BASIS)
    ("variable_code = 'excess_ice_content' AND COALESCE(unit_norm, 'percent') = 'percent'", "value_norm > 100",
     "excess-ice content above 100 %: {x:g} %; ice in excess of the pore volume cannot exceed the frozen volume"),
    # (2026-11-19, NTGS OR 2019-012 before its values were released) a mass or volume share of water or ice cannot be negative; a dry-basis
    # value below 0 is a wet-basis value above 100 % converted (2026-11-14 database: Ensom et al. 2020 6, ADC A2Q23R08G 1, PANGAEA 959782 1)
    ("variable_code IN ('water_content_gravimetric_dry', 'water_content_gravimetric_wet', 'water_content_volumetric', 'ice_content_gravimetric', "
     "'ice_content_volumetric', 'visible_ice_content') AND COALESCE(unit_norm, 'percent') = 'percent'", "value_norm < 0",
     "water or ice content below 0: {x:g} %; a share of the mass or volume cannot be negative (on a dry basis: a wet-basis value above 100 % "
     "converted)"),
)
DRY_BASIS_MAX = 5000.0       # % of the dry mass


def consistency(c, out):
    """(critique 2026-11-04) pairs of values of one sample and source that cannot both hold as printed, when each alone is possible. The
    two rows get a note ('[audit-fix:consistency] ...'), their qc_flag is not changed: which of the two is wrong is not known, and the two
    can come from different states of the sample (a dry density measured after thaw, a water content of the frozen sample).
      volume      dry bulk density rho_d (g/cm3) and dry-basis water content w (%): solids rho_d / 2.65 plus water w/100 x rho_d (at 1 g/cm3)
                  fill more than VOLUME_MAX of the sample's volume (taken at their smallest values; ice needs 9 % more room still)
      ice_vol     volumetric ice above what w and rho_d allow: w/100 x rho_d / 0.917 x 100 + 5 points
      visible     visible ice more than 5 points above the volumetric ice of the sample
      cn_printed  a printed TOC/TN mass ratio more than 20 % from TOC / TN of the same sample and source"""
    n = Counter()
    d = defaultdict(lambda: defaultdict(list))
    want = ("dry_bulk_density", "water_content_gravimetric_dry", "ice_content_volumetric", "visible_ice_content", "total_organic_carbon",
            "total_nitrogen", "toc_tn_ratio_mass")
    for mid, smp, src, var, x, qn in c.execute(
            f"""SELECT measurement_id, sample_id, source_id, variable_code, value_norm, qc_note FROM measurement
                WHERE sample_id IS NOT NULL AND aggregate_id IS NULL AND value_norm IS NOT NULL AND COALESCE(qc_flag, '') NOT IN ('questionable', 'bad')
                AND COALESCE(censoring, 'none') IN ('none', 'approx') AND COALESCE(statistic, 'value') IN ('value', 'mean', 'median')
                AND variable_code IN ({','.join('?' * len(want))})""", want).fetchall():
        d[(smp, src)][var].append((mid, x, qn))

    def note(rows, key, text):
        for mid, _, qn in rows:
            if not marked(qn, "consistency"):
                c.execute("UPDATE measurement SET qc_note = ? WHERE measurement_id = ?", (note_add(qn, "consistency", text), mid))
        n[key] += 1
    for v in d.values():
        rho, w = v.get("dry_bulk_density"), v.get("water_content_gravimetric_dry")
        if rho and w:
            r0, w0 = min(x for _, x, _ in rho), min(x for _, x, _ in w)
            vol = r0 / 2.65 + w0 / 100 * r0
            if r0 > 0 and vol > VOLUME_MAX:
                note(rho + w, "volume", f"dry bulk density {r0:g} g/cm3 and dry-basis water content {w0:g} % of this sample fill "
                                        f"{vol:.2f} of its volume (solids at 2.65, water at 1.0 g/cm3): one of the two is wrong, or they "
                                        f"belong to different states of the sample (thawed / frozen)")
            iv = v.get("ice_content_volumetric")
            if iv and r0 > 0:
                cap = w0 / 100 * r0 / 0.917 * 100 + 5
                hi = [r for r in iv if r[1] > cap]
                if hi:
                    note(hi, "ice_vol", f"volumetric ice above the {cap - 5:.0f} % that water content {w0:g} % and dry density {r0:g} g/cm3 allow")
        iv, vis = v.get("ice_content_volumetric"), v.get("visible_ice_content")
        if iv and vis:
            top = max(x for _, x, _ in iv)
            hi = [r for r in vis if r[1] > top + 5]
            if hi:
                note(hi, "visible", f"visible ice above the volumetric ice of the sample ({top:g} %); visible ice is part of the ice")
        toc, tn, cn = v.get("total_organic_carbon"), v.get("total_nitrogen"), v.get("toc_tn_ratio_mass")
        if toc and tn and cn and min(x for _, x, _ in tn) > 0:
            calc = statistics.median(x for _, x, _ in toc) / statistics.median(x for _, x, _ in tn)
            off = [r for r in cn if calc > 0 and abs(r[1] / calc - 1) > 0.20]
            if off and calc >= CN_MIN:
                note(off, "cn_printed", f"printed TOC/TN differs by more than 20 % from TOC / TN of the same sample ({calc:.1f})")
    out["consistency"] = dict(n)


VOLUME_MAX = 1.15


# (critique 2026-11-04) one variable code held quantities measured differently, and the analysis layer's means mixed them: LOI at
# 950 C (carbonate loss, Palmtag 2,881 rows, median 0.9 % against 8.5 % at 550 C) with LOI at 550 C; pH in CaCl2 or KCl (0.3-1 unit
# lower) and of saturated pastes with pH in water. The column as the source prints it decides; the value is kept, the code changes.
SPLIT_RULES = (
    ("loss_on_ignition", re.compile(r"950"), "loss_on_ignition_950", "loss on ignition at 950 C, a carbonate proxy, not organic matter"),
    ("ph_sediment", re.compile(r"(?i)cacl"), "ph_cacl2", "pH in a CaCl2 suspension"),
    ("ph_sediment", re.compile(r"(?i)kcl"), "ph_kcl", "pH in a KCl suspension"),
    ("ph_sediment", re.compile(r"(?i)paste"), "ph_paste", "pH of a saturated paste"),
)


def variable_split(c, out):
    n = Counter()
    for var, pat, new, why in SPLIT_RULES:
        for mid, vag, qn in c.execute("SELECT measurement_id, COALESCE(variable_as_given, ''), qc_note FROM measurement WHERE variable_code = ?",
                                      (var,)).fetchall():
            if pat.search(vag):
                c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?",
                          (new, note_add(qn, "variable_split", f"was {var}: {why} (column '{vag[:80]}')"), mid))
                n[f"{var} -> {new}"] += 1
    out["variable_split"] = dict(n)


# (critique 2026-11-04) ENA permafrost samples: 'depth' up to 5,421 m (Svalbard, 78.2 N) where the checklist asks for metres. A depth
# below ENA_DEPTH_MAX in a permafrost sample collection is an elevation or another unit; the position is removed, the sample says so.
ENA_SOURCE = "src:ena:permafrost_samples"
ENA_DEPTH_MAX = 100.0        # m


def ena_depths(c, out):
    n = 0
    for pid, smp, v, t, b, u in c.execute(
            """SELECT p.position_id, p.sample_id, p.value, p.top, p.bottom, p.unit FROM position p WHERE p.axis = 'depth_below_surface'
               AND p.sample_id IN (SELECT entity_id FROM occurrence WHERE entity_kind = 'sample' AND source_id = ?)""", (ENA_SOURCE,)).fetchall():
        f = UNIT_TO_M.get(u)
        deep = [x for x in (v, t, b) if x is not None]
        if f is None or not deep or max(deep) * f <= ENA_DEPTH_MAX:
            continue
        note = c.execute("SELECT note FROM sample WHERE sample_id = ?", (smp,)).fetchone()[0]
        c.execute("DELETE FROM position WHERE position_id = ?", (pid,))
        c.execute("UPDATE sample SET note = ? WHERE sample_id = ?",
                  (note_add(note, "ena_depths", f"depth {max(deep):g} {u} as given removed: deeper than {ENA_DEPTH_MAX:g} m, an elevation or "
                                                "another unit in the ENA 'depth' field"), smp))
        n += 1
    out["ena_depths"] = {"positions_removed": n}


UNIT_TO_M = {"m": 1.0, "cm": 0.01, "mm": 0.001}


# (E. Makopoulou, 2026-11-05) how each source determined its excess-ice content, from its own documentation: the method record every
# excess-ice value carries (core/method; method in the release). source -> (name, description, standard_ref). A source whose rows
# name their own method (ExcessIceMeth of the Alaska permafrost soils database) takes it per row from EXCESS_ICE_ROW_METHOD.
_SHUR = "Shur et al. (2021), as cited by the source"
EXCESS_ICE_METHODS = {
    "src:adc:A2H12V928": ("frozen and oven-dried masses (Shur et al., 2021)",
                          "Ground-ice contents determined from the weight of the soil in frozen state and after oven-drying (90 °C, 72 h); "
                          "gravimetric and volumetric moisture contents and excess-ice contents determined according to Shur et al. (2021, "
                          "Supporting Information: Methods S1) (package metadata)", _SHUR),
    "src:adc:A2C53F343": ("frozen and oven-dried masses (Shur et al., 2021)",
                          "Ice contents determined from the weight of the soil in frozen state and after oven-drying (90 °C, 72 h); "
                          "excess-ice contents determined according to Shur et al. (2021) (package metadata)", _SHUR),
    "src:adc:A24B2X68B": ("frozen and oven-dried masses (Shur et al., 2021)",
                          "Gravimetric and volumetric moisture content and excess ice content measured following the protocols of Shur et al. "
                          "(2021) (package metadata); values from the borehole-log PDF, transcribed by hand (2026-11-07)", _SHUR),
    "src:adc:A22J6853K": ("not stated by the source", "Excess ice content, % (volume); the package does not describe how it was determined", None),
    "src:adc:A2445HF16": ("not stated by the source", "Excess ice content, % vol; the package does not describe how it was determined", None),
    "src:gsc:of4924": ("not stated by the source", "Excess moisture content expressed as a percent of the total volume (database "
                                                   "documentation, Smith et al., 2005); the determination is not described", None),
    "src:pangaea:988280": ("not stated by the source", "PANGAEA parameter 'Ice, excess [%]' without method or comment", None),
    "src:adc:A27P8TG0G": ("not stated for this sample", "ExcessIcePct, volume of ice in excess of pore space; the row names no method "
                                                       "(ExcessIceMeth empty)", None),
}
EXCESS_ICE_ROW_METHOD = {   # ExcessIceMeth of src:adc:A27P8TG0G (field descriptions of the package)
    "M": ("measured: water decanted after thawing", "Excess ice measured as the water decanted from the thawed sample (ExcessIceMeth M)", None),
    "C": ("calculated from the bulk-to-dry density ratio", "Excess ice calculated from the ratio of bulk to dry density (ExcessIceMeth C)", None),
}
# a column the source names a volumetric water content, filed as excess ice (Grinter 2017: 'VWC (%)' of ice-wedge ice, 94.7-99.6 %)
EXCESS_ICE_RELABEL = {("src:doi:10.20381/ruor-20145", "VWC (%)"): "water_content_volumetric"}


def _method_id(key):
    import hashlib
    import base64
    return "mth:" + base64.b32encode(hashlib.sha1(key.encode()).digest()).decode()[:12]


def method_fill(c, out):
    """(2026-11-05) the method record of every excess-ice value (EXCESS_ICE_METHODS / EXCESS_ICE_ROW_METHOD); values that already carry
    a method keep it. And EXCESS_ICE_RELABEL: a column filed as excess ice that the source names otherwise."""
    n, rel = Counter(), Counter()
    for (src, vag), nvar in EXCESS_ICE_RELABEL.items():
        for mid, qn in c.execute("SELECT measurement_id, qc_note FROM measurement WHERE source_id = ? AND variable_code = 'excess_ice_content' "
                                 "AND variable_as_given = ?", (src, vag)).fetchall():
            if marked(qn, "method_fill"):
                continue
            c.execute("UPDATE measurement SET variable_code = ?, qc_note = ? WHERE measurement_id = ?",
                      (nvar, note_add(qn, "method_fill", f"was excess_ice_content: the source names the column '{vag}', a volumetric "
                                                         "water content (of ice-wedge ice)"), mid))
            rel[src] += 1

    def ensure(src, key, spec):
        mid = _method_id(f"excess_ice|{src}|{key}")
        if not c.execute("SELECT 1 FROM method WHERE method_id = ?", (mid,)).fetchone():
            c.execute("INSERT INTO method (method_id, method_code, name_as_given, instrument, standard_ref, description, source_id) "
                      "VALUES (?, NULL, ?, NULL, ?, ?, ?)", (mid, spec[0], spec[2], spec[1], src))
        return mid
    rows = c.execute("""SELECT m.measurement_id, m.source_id, o.extra_as_given FROM measurement m
                        LEFT JOIN occurrence o ON o.occurrence_id = m.occurrence_id
                        WHERE m.variable_code = 'excess_ice_content' AND m.method_id IS NULL""").fetchall()
    for mid, src, extra in rows:
        spec, key = EXCESS_ICE_METHODS.get(src), "source"
        if src == "src:adc:A27P8TG0G":
            try:
                code = (json.loads(extra or "{}").get("ExcessIceMeth") or "").strip().upper()[:1]
            except (ValueError, AttributeError):
                code = ""
            if code in EXCESS_ICE_ROW_METHOD:
                spec, key = EXCESS_ICE_ROW_METHOD[code], code
        if spec is None:
            n["no method known: " + src] += 1
            continue
        c.execute("UPDATE measurement SET method_id = ? WHERE measurement_id = ?", (ensure(src, key, spec), mid))
        n[f"{src} {key}"] += 1
    out["method_fill"] = {"excess_ice_methods": dict(n), "relabelled": dict(rel)}


def material_ice(c, out):
    """(critique 2026-11-04) a sample coded as ice (MAT_ICE) whose dry-basis water or ice content is below ICE_MIN_W holds more sediment
    than water: it is ice-rich sediment (MAT_SED), not ice (OF4924 42 of 56). Its largest value decides; flagged values are left out.
    (2026-11-07) Measured values only: a value PROBE derived (dry_from_wet) never reclasses a sample. On the rebuild of 7 November the
    derived dry-basis values of PANGAEA 823392 (Schwamborn et al. 2014, El'gygytgyn core 5011-3) turned 301 pore-ice hydrochemistry records,
    published under the IDs of sediment samples whose wet-basis water content they carry, into sediment."""
    n = 0
    for smp, w, note in c.execute(f"""SELECT s.sample_id, MAX(m.value_norm), s.note FROM sample s JOIN measurement m ON m.sample_id = s.sample_id
                                     WHERE s.material_type_code = 'MAT_ICE' AND m.variable_code IN ('water_content_gravimetric_dry', 'ice_content_gravimetric')
                                     AND m.value_norm IS NOT NULL AND COALESCE(m.qc_flag, '') NOT IN ('questionable', 'bad')
                                     AND COALESCE(m.statistic, 'value') IN ('value', 'mean', 'median') AND COALESCE(m.is_derived, 0) = 0
                                     GROUP BY s.sample_id HAVING MAX(m.value_norm) < {ICE_MIN_W}""").fetchall():
        if marked(note, "material_ice"):
            continue
        c.execute("UPDATE sample SET material_type_code = 'MAT_SED', note = ? WHERE sample_id = ?",
                  (note_add(note, "material_ice", f"was MAT_ICE: dry-basis water or ice content {w:g} % < {ICE_MIN_W:g} %, more sediment "
                                                  "than ice by mass; ice-rich sediment"), smp))
        n += 1
    out["material_ice"] = {"MAT_ICE -> MAT_SED": n}


ICE_MIN_W = 50.0


# (verification round 6, 2026-10-29) a value as given that is a plain number (decimal point, no thousands comma, no unit): read with float()
PLAIN_NUMBER = re.compile(r"\s*[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*")
# corrections above that change value_norm on purpose and say so in qc_note: not slips
IDENTITY_EXEMPT = ("fraction_pct", "thousands_ages", "unit_relabel")


def identity_flag(c, out):
    """(R6 2026-10-29, FIXES_R6 S2; reviewers' identity-but-x10 rows of batches 16-27) a measurement whose normalisation says 'identity'
    but whose value_norm is not the value as given (float(value_as_given) when it is a plain number, else value_num) is flagged
    questionable, value kept, with both numbers in the note. Derived rows (is_derived = 1: a class from a cumulative curve, a computed
    value) and rows a correction above changed on purpose (fraction_pct, thousands_ages, unit_relabel) are not slips. Censored and range
    values are left out, as in identity_check. On the database of 2026-10-28 no row qualified (2,453 derived rows differ by design)."""
    n = Counter()
    for mid, src, vag, num, vn, qn in c.execute(
            "SELECT measurement_id, source_id, value_as_given, value_num, value_norm, qc_note FROM measurement WHERE normalisation LIKE 'identity%' "
            "AND value_norm IS NOT NULL AND COALESCE(censoring, 'none') IN ('none', 'approx') AND COALESCE(is_derived, 0) = 0").fetchall():
        if marked(qn, "identity_flag") or any(marked(qn, k) for k in IDENTITY_EXEMPT):
            continue
        v = float(vag) if PLAIN_NUMBER.fullmatch(vag or "") else num
        if v is None or abs(vn - v) <= 1e-6 * max(1.0, abs(v)):
            continue
        ratio = f" ({vn / v:.4g} x the value as given)" if v else ""
        c.execute("UPDATE measurement SET qc_flag = 'questionable', qc_note = ? WHERE measurement_id = ?",
                  (note_add(qn, "identity_flag", f"normalisation 'identity' but the stored value {vn:g} differs from the value as given "
                                                 f"'{vag}'{ratio}: a conversion the normalisation does not record, or a slip; value kept"), mid))
        n[src] += 1
    out["identity_flag"] = {"rows_flagged": sum(n.values()), "by_source": n.most_common(30)}


DRY_FROM_WET = {"water_content_gravimetric_wet": "water_content_gravimetric_dry"}


def dry_from_wet(c, out):
    """(decision of the authors, 2026-11-07, from E. Makopoulou's review of 2026-11-05) a dry-basis gravimetric water content derived from the wet-basis one of
    the same sample, w_dry = 100 w_wet / (100 - w_wet) (%), for the samples that have no dry-basis value: the analysis layer reads one
    variable, and 6,622 samples (Palmtag et al. 2022 3,851) had only the wet basis. The new row keeps the wet value as given (value,
    unit, column name, locator, occurrence, source): only value_norm is computed, and is_derived = 1 with the formula in derivation.
    Not derived: censored or range values, flagged rows, wet values of 100 % or more (no dry mass), aggregates. Samples that carry both
    bases check the formula: on the database of 2026-11-06 all 4,077 pairs agree within 2 % (5 sources compute one from the other)."""
    n, chk = Counter(), []
    have = defaultdict(list)
    for smp, var, x, qn in c.execute("""SELECT sample_id, variable_code, value_norm, qc_note FROM measurement WHERE sample_id IS NOT NULL
                                        AND aggregate_id IS NULL AND variable_code IN (?, ?) AND value_norm IS NOT NULL""",
                                     (*DRY_FROM_WET, *DRY_FROM_WET.values())):
        have[(smp, var)].append((x, marked(qn, "dry_from_wet")))
    cols = [r[1] for r in c.execute("PRAGMA table_info(measurement)")]
    rows = c.execute(f"""SELECT {', '.join(cols)} FROM measurement WHERE variable_code IN ({','.join('?' * len(DRY_FROM_WET))}) AND sample_id IS NOT NULL
                         AND aggregate_id IS NULL AND value_norm IS NOT NULL AND value_norm >= 0 AND COALESCE(unit_norm, 'percent') = 'percent'
                         AND COALESCE(qc_flag, '') NOT IN ('questionable', 'bad') AND COALESCE(censoring, 'none') IN ('none', 'approx')
                         AND COALESCE(statistic, 'value') IN ('value', 'mean', 'median')""", tuple(DRY_FROM_WET)).fetchall()
    import hashlib
    import base64
    for row in rows:
        m = dict(zip(cols, row))
        w, dry_var = m["value_norm"], DRY_FROM_WET[m["variable_code"]]
        if w >= 100:
            n["wet_100_or_more_not_derived"] += 1
            continue
        dw = 100 * w / (100 - w)
        if have.get((m["sample_id"], dry_var)):
            if any(d for _, d in have[(m["sample_id"], dry_var)]):
                n["derived_before"] += 1                                       # a second run on the same database
                continue
            meas = have[(m["sample_id"], dry_var)][0][0]
            if meas > 0:
                chk.append(dw / meas)
            n["sample_has_a_dry_value_not_derived"] += 1
            continue
        mid = "msr:" + base64.b32encode(hashlib.sha1((m["measurement_id"] + "|dry_from_wet").encode()).digest()).decode()[:12]
        new = dict(m, measurement_id=mid, variable_code=dry_var, value_norm=round(dw, 6), unit_norm="percent", is_derived=1,
                   normalisation=f"derived: dry basis from the wet-basis value as given, 100 w / (100 - w) (w = {w:g} %)",
                   derivation=(f"dry-basis water content computed by PROBE from the source's wet-basis water content of the same sample "
                               f"({m['measurement_id']}, {w:g} % of the wet mass): 100 x {w:g} / (100 - {w:g}) = {dw:.4g} % of the dry mass"),
                   qc_note=note_add(None, "dry_from_wet", f"derived from {m['measurement_id']} (wet basis {w:g} %); value_as_given is the wet value"))
        c.execute(f"INSERT OR IGNORE INTO measurement ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [new[k] for k in cols])
        n["derived"] += 1
        n[f"derived:{m['source_id']}"] += 1
    chk.sort()
    by_src = Counter({k.split(":", 1)[1]: v for k, v in n.items() if k.startswith("derived:")})
    out["dry_from_wet"] = {"derived": n["derived"], "wet_100_or_more_not_derived": n["wet_100_or_more_not_derived"],
                           "sample_has_a_dry_value_not_derived": n["sample_has_a_dry_value_not_derived"],
                           "check_pairs": len(chk), "check_within_2pct": sum(abs(r - 1) <= 0.02 for r in chk),
                           "check_median_ratio": round(statistics.median(chk), 4) if chk else None, "by_source": by_src.most_common(20)}


def identity_check(c, out):
    """Report only (verification): measurements whose normalisation says 'identity' but whose value_norm is not
    the value as parsed (uncensored rows), and those left without value_norm under an identity note (the loader empties value_norm
    when the unit it reached is not the variable's). The check caught 9 of the 32 planted errors of round 4. Nothing is changed."""
    q = """SELECT source_id, COUNT(*) FROM measurement WHERE normalisation LIKE 'identity%' AND COALESCE(censoring, 'none') IN ('none', 'approx')
           AND value_num IS NOT NULL AND {cond} AND COALESCE(qc_note, '') NOT LIKE '%[audit-fix:fraction_pct]%'
           AND COALESCE(qc_note, '') NOT LIKE '%[audit-fix:thousands_ages]%' AND COALESCE(qc_note, '') NOT LIKE '%[audit-fix:unit_relabel]%'
           GROUP BY 1 ORDER BY 2 DESC"""
    differ = c.execute(q.format(cond="value_norm IS NOT NULL AND ABS(value_norm - value_num) > 1e-9 * MAX(1, ABS(value_num))")).fetchall()
    empty = c.execute(q.format(cond="value_norm IS NULL")).fetchall()
    out["identity_check"] = {"value_norm_differs": sum(n for _, n in differ), "differs_by_source": differ[:30],
                             "value_norm_empty": sum(n for _, n in empty), "empty_by_source": empty[:30]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db" / "psdb.gpkg"))
    ap.add_argument("--dry-run", action="store_true", help="compute and print, roll back")
    ap.add_argument("--summary", default=str(ROOT / "hpc" / "out" / "summary_corrections.json"))
    a = ap.parse_args()
    c = sqlite3.connect(a.db, timeout=600)
    out = {"db": a.db, "date": TODAY, "dry_run": a.dry_run}
    # (source-complete review, 2026-10-27) impossible runs before material_oc: a value flagged questionable does not decide a sample's material
    # (verification round 6, 2026-10-29) identity_flag runs after the corrections that change value_norm on purpose and before impossible / material_oc
    # (critique 2026-11-04) variable_split before every rule that reads LOI or pH; consistency after impossible (it skips flagged values);
    # material_ice after material_oc
    # (2026-11-05) method_fill before impossible: the relabelled Grinter column is tested as what it is
    for step in (cn_basis, cn_decided, dedupe, column_relabel, unit_relabel, variable_split, method_fill, delta_swap, fraction_pct, zero_density, nodata_codes,
                 ena_depths, thousands_ages, identity_flag, impossible, consistency, dry_from_wet, material_oc, material_ice, latlon_swap, lon_sign,
                 site_coords, site_widen, identity_check):
        step(c, out)
        print(step.__name__, json.dumps(out.get(step.__name__, out.get(step.__name__ + "_flags")), default=str)[:400], flush=True)
    if a.dry_run:
        c.rollback()
    else:
        c.commit()
        Path(a.summary).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    c.close()


if __name__ == "__main__":
    main()
