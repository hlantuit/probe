"""Recompute every count quoted in VERIFICATION.md / soil_horizon_vocab.md and run consistency checks.
Run after build_vocab.py:  PYTHONUTF8=1 python verify_counts.py"""
import csv, re, subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "sources"
vocab = list(csv.DictReader(open(HERE / "soil_horizon_vocab.csv", encoding="utf-8")))
xw = list(csv.DictReader(open(HERE / "crosswalk_usda_wrb.csv", encoding="utf-8")))
ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok &= bool(cond)


print(f"vocab rows: {len(vocab)}")
for k, n in sorted(Counter(r["scheme"] for r in vocab).items()):
    print(f"  scheme {k}: {n}")
for k, n in sorted(Counter((r["scheme"], r["element_type"]) for r in vocab).items()):
    print(f"  {k[0]:8s} {k[1]:15s} {n}")
print("  status:", dict(Counter(r["status"] for r in vocab)))
print("  permafrost_relevance:", dict(Counter(r["permafrost_relevance"] for r in vocab)))
print(f"crosswalk rows: {len(xw)}")
print("  relation:", dict(Counter(r["relation"] for r in xw)))
print("  level:", dict(Counter(r["level"] for r in xw)))
print("  basis:", dict(Counter(r["basis"] for r in xw)))
print("  taxon rows by basis:", dict(Counter(r["basis"] for r in xw if r["level"] == "taxon")))

# uniqueness of (scheme, code, applies_to, label)
keys = Counter((r["scheme"], r["code"], r["applies_to"], r["label"]) for r in vocab)
check(all(v == 1 for v in keys.values()), "no duplicate (scheme, code, applies_to, label) rows")
check(all(r["source"].strip() for r in vocab), "every vocab row has a source")
check(all(r["source"].strip() for r in xw), "every crosswalk row has a source")

# USDA suffix list in KST 2022 ch.18 text vs vocab
ch18 = (SRC / "kst_ch18.txt").read_text(encoding="utf-8", errors="replace")
seg = ch18[ch18.index("Suffix Symbols"):ch18.index("Conventions for Using Letter Suffixes")]
kst_suffixes = sorted(set(re.findall(r"^([a-z]{1,2}) [A-Z]", seg, flags=re.M)))
voc_usda_suf = sorted(r["code"] for r in vocab if r["scheme"] == "USDA" and r["element_type"] == "suffix" )
print(f"KST 2022 ch.18 suffix headings parsed: {len(kst_suffixes)} -> {' '.join(kst_suffixes)}")
check(kst_suffixes == voc_usda_suf, "vocab USDA suffixes == KST 2022 ch.18 suffix list")
check("@" not in ch18, "'@' absent from KST 2022 ch.18 text")

kst_all = (SRC / "kst_raw.txt").read_text(encoding="utf-8", errors="replace")
at_lines = [l for l in kst_all.splitlines() if "@" in l]
print(f"lines containing '@' in whole KST 2022 text: {len(at_lines)}; all are e-mail addresses: "
      f"{all('usda.gov' in l or 'intake@' in l for l in at_lines)}")
fb = (SRC / "fb.txt").read_text(encoding="utf-8", errors="replace")
print(f"lines containing '@' in Field Book v3.0 text: {sum('@' in l for l in fb.splitlines())}")
fao = (SRC / "fao_raw.txt").read_text(encoding="utf-8", errors="replace")
print(f"lines containing '@' in FAO 2006 text: {sum('@' in l for l in fao.splitlines())} (includes the e-mail on the copyright page)")

# masters
check(sorted(r["code"] for r in vocab if r["scheme"] == "USDA" and r["element_type"] in ("master_horizon", "layer") and r["code"] != "Wf")
      == sorted("O L V A E B C R M W".split()), "USDA masters = the 10 letters of KST p.377 (O L V A E B C R M W)")
check(sorted(r["code"] for r in vocab if r["scheme"] == "WRB" and r["element_type"] in ("master_horizon", "layer"))
      == sorted("H O A E B C R I W".split()), "WRB masters = the 9 symbols of Table 10.1")
check(sorted(r["code"] for r in vocab if r["scheme"] == "FAO2006" and r["element_type"] in ("master_horizon", "layer"))
      == sorted("H O A E B C R I L W".split()), "FAO 2006 masters = the 10 letters of p.67")

# WRB suffixes: Latin letters present as standalone lines in the Annex 3 text; Greek ones from the page image (9)
a3 = (SRC / "wrb_annex3.txt").read_text(encoding="utf-8", errors="replace")
seg = a3[a3.index("10.2 Suffixes"):a3.index("I and W layers have no suffixes")]
latin = sorted(set(re.findall(r"^([a-z@])\s*$", seg, flags=re.M)))
wrb_suf = [r for r in vocab if r["scheme"] == "WRB" and r["element_type"] == "suffix"]
wrb_codes = sorted(set(r["code"] for r in wrb_suf))
print(f"WRB Table 10.2 Latin/@ symbols parsed from text: {len(latin)} -> {' '.join(latin)}")
print(f"WRB suffix rows in vocab: {len(wrb_suf)} (distinct symbols {len(wrb_codes)}; e and i each have two meanings)")
check(set(latin) <= set(wrb_codes), "every Latin/@ WRB suffix parsed from Annex 3 text is in vocab")
greek = [c for c in wrb_codes if not re.match(r"[a-z@]$", c)]
print(f"WRB Greek suffixes in vocab (transcribed from rendered p.228): {len(greek)} -> {' '.join(greek)}")

fao_suf = [r for r in vocab if r["scheme"] == "FAO2006" and r["element_type"] == "suffix"]
print(f"FAO 2006 Table 85 rows in vocab: {len(fao_suf)} (transcribed from rendered p.72)")

# Gelisol taxa
gg = [r for r in vocab if r["scheme"] == "USDA" and r["element_type"] == "great_group" and r["definition"].startswith("[")]
gel = [r for r in gg if not r["definition"].startswith("[Histosols]")]
print(f"Gelisol great groups in vocab: {len(gel)} "
      f"(Histels {sum(r['definition'].startswith('[Histels]') for r in gel)}, "
      f"Orthels {sum(r['definition'].startswith('[Orthels]') for r in gel)}, "
      f"Turbels {sum(r['definition'].startswith('[Turbels]') for r in gel)})")
kgel = (SRC / "kst_gelisols.txt").read_text(encoding="utf-8", errors="replace")
for r in gel:
    check(re.search(r"\b" + r["code"] + r", p\. ?\d+", kgel) is not None, f"great group {r['code']} found in KST Gelisols key text")
taxa_in_xw = {r["usda_code"] for r in xw if r["level"] == "taxon"}
check(all(r["code"] in taxa_in_xw for r in gel), "every Gelisol great group has a crosswalk row")

# crosswalk coverage
usda_codes = {r["code"] for r in vocab if r["scheme"] == "USDA"}
wrb_vocab = {r["code"] for r in vocab if r["scheme"] == "WRB"}
check(all(r["usda_code"] in usda_codes for r in xw), "every crosswalk usda_code exists in the USDA vocab")
for code in voc_usda_suf:
    check(any(r["usda_code"] == code for r in xw), f"USDA suffix {code} has a crosswalk row")
missing = sorted({r["wrb_code"] for r in xw if r["level"] != "taxon" and r["wrb_code"] and r["wrb_code"] not in wrb_vocab})
print(f"crosswalk wrb_code values (non-taxon) that are compound designations not listed as vocab rows: {missing}")
print(f"no-equivalent rows have empty wrb_code: {all((r['wrb_code']=='') == (r['relation']=='no-equivalent') for r in xw if r['level']!='taxon')}")

cry = ("Glacic Turbic Subaquatic Tidalic Reductaquic Oxyaquic Leptic Histic Andic Mollic Umbric Natric Salic Spodic Retic Alic Luvic "
       "Calcic Wapnic Yermic Protic Cambic Coarsic Skeletic Haplic").split()
print(f"Cryosols principal qualifiers transcribed from WRB p.98 image: {len(cry)}; of these in vocab: "
      f"{sum(c in wrb_vocab for c in cry)}")
print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
