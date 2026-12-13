"""Load the repositories harvested to harvest_databases/raw/ that are not in the database yet, into the EXISTING database
$PSDB/db/psdb.gpkg (append only; the file is never deleted, it is created with loader.create_db only when it is absent).

One sub-adapter per repository; what each can load depends on what the harvest really holds (checked by hpc/repos_probe.py):
  adc         NSF Arctic Data Center: 137 packages (EML + tabular files). Kanevskiy's Alaska cryostratigraphy / ground-ice sets first. Columns are
              mapped to nomenclature/vocab/slot_variable.csv from the EML attribute lists (names, definitions, units, missing-value codes), then
              by hpc/repos_colmap.py rules, then (for what is left) by the cached proposals of the local LLM job hpc/repos_colmap_llm.py, and
              last by hand (hpc/repos_colmap_overrides.json). Implemented in hpc/repos_adc.py.
  ncscd       Hugelius et al. 2013 (ESSDD) pedon table: one row per pedon (524), no horizons. Sites and sampling features (pit), every
              column verbatim in occurrence.extra_as_given, identity assertions against the pedons already loaded (Palmtag 2022, KSSL, NPDB).
  biosamples  ENA BioSample table (22,595 rows), MG-RAST search results (445 rows), GBIF dataset lists (dataset level only). Samples carry
              location, depth, date, material as given and the accession numbers (ena_biosample, mgrast sample / metagenome ids) as identifiers.
  ncdc        NIEER / NCDC portal records: the harvest holds METADATA JSON only (no data files). Inventory + a loader that is ready for the
              day data tables appear under raw/ncdc/<uuid>/.
  nsidc       NSIDC catalogue (OpenSearch XML): metadata only. Inventory; GGD601 is reported as already loaded by hpc/soils_adapter.py.
  datacite    DataCite candidate metadata: nothing is loaded; the summary says what is downloadable and what is already in the database.

Rules (also written into the bundles' curation notes), as in hpc/compilations_adapter.py, hpc/canada_adapter.py and hpc/soils_adapter.py:
- Values, units and labels are kept as given. Missing-value codes of a source (empty, 'NA', -999, the EML missingValueCode) are not
  loaded as values; they are counted. Suspected source errors are never corrected: the value is loaded and flagged.
- MASS BASES ARE NEVER ASSUMED. A gravimetric water or ice content is loaded as dry-basis (or wet-basis) only when the data prove it
  (masses in the same row, or values above 100 %) or the source says so; otherwise it stays verbatim and is listed for a person.
- Columns without a variable in nomenclature/vocab/slot_variable.csv are NOT loaded as measurements; they stay verbatim in
  occurrence.extra_as_given and are tallied (summary: mappings that need a person). If an LLM is used it only maps columns to
  variables; code copies every value.
- IDENTITY, NEVER A SECOND COPY. A new sampling feature plausibly the same as one already in the database (shared id, or coordinates plus
  horizon depths and a value fingerprint) gets an identity_assertion (same_as; certain / probable / possible; evidence and conflict stated;
  nothing is merged). When it shares its id, lies within the combined location uncertainty and has >= 80 % of its depth intervals in common
  it IS that feature: no second site / feature / interval is built; its rows become occurrences of the existing feature, the samples that are
  already there (same depth interval, every variable present with an agreeing value) get an occurrence of the new source only, everything
  else (new depths, new variables) is loaded onto the existing feature. Later versions of one dataset (the Jorgenson Alaska soils 2023 / 2024 /
  2026 packages) are handled this way. A source whose DOI is already in the database is not created twice; a package whose title is in the
  citation of another source is reported (summary: sources_with_the_same_title_already_in_the_database).
- Rows whose primary key already exists are dropped, so a second run adds nothing.
Writes $PSDB/hpc/out/summary_repos.json: per repository the packages or files seen, sample-level or not, what was loaded (sources, sites,
sampling features, samples, measurements), rejected bundles (must be 0), reconciliation of the source rows against the database, spot
checks re-read from the source files, identity assertions and the mappings that need a person. Exit code 3 (and a PROBLEMS list) when a
repository failed, a bundle was rejected, a reconciliation line is unbalanced or a spot check failed (a --limit run does not balance,
by design). Run order: pangaea -> compilations -> canada -> soils -> yukon -> THIS script -> scope_check -> counts.
  python hpc/repos_adapter.py [--only adc,ncscd,biosamples,ncdc,nsidc,datacite] [--db PATH] [--summary PATH] [--limit N] [--no-match]
  tests only: --adc-only A21V5BG5T,... | --adc-skip A21V5BG5T,... (package folder endings), --raw-root DIR (synthetic data), --out-dir DIR (CSV reports; env REPOS_OUT_DIR)
Test on a COPY of the database, never on the live file (the copy is made with the online backup API, which is safe while another job writes; the whole
adapter takes about 15-25 minutes, so the default queue of the sbatch is enough; run the same command twice: the second run must load nothing):
  python -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True,timeout=900); d=sqlite3.connect(sys.argv[2]); s.backup(d,pages=2000); d.close()" db/psdb.gpkg $DATA/test_repos/copy.gpkg
  sbatch -J psdb_repos_test hpc/jobs/repos_adapter.sbatch --db $DATA/test_repos/copy.gpkg --out-dir $DATA/test_repos/out --summary $DATA/test_repos/out/summary.json --bundles $DATA/test_repos/b
  (REPOS_OUT_DIR=<dir> sets where hpc/repos_colmap.py looks for colmap_adc_llm.jsonl; --adc-only splits the Arctic Data Center packages into shards that must be run
  in the global package order of the run, never in another order, or the second pass adds identity assertions)
Albedo:  sbatch -J psdb_repos --dependency=afterany:<previous database writer> hpc/jobs/repos_adapter.sbatch      (or the whole chain: bash hpc/jobs/repos_chain.sh <ids>)
         (optional, once, before it: sbatch hpc/jobs/repos_colmap.sbatch = the local LLM maps the columns the rules leave undecided; the adapter then reads
         hpc/out/colmap_adc_llm.jsonl; hpc/out/colmap_adc.json is the reviewable merge)
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
sys.path.insert(0, str(PSDB / "hpc"))
import repos_lib as L  # noqa: E402
from repos_core import (order_of_source, ORDER_CONST, Bundle, Ctx, Runner, Matcher, add_alt_id, add_depth, add_external, add_measurement, add_occurrence, add_site_sf,  # noqa: E402
                        add_source, identity_rows, per_source_counts, digest, jdump, rel_path, slug, norm_id, nfc, ids, loader, parse, validator,
                        location_from_coords, iso_date_any, parse_coord, TODAY, RAISED_BY, PLAIN)

DB = PSDB / "db" / "psdb.gpkg"
OUT = Path(os.environ["REPOS_OUT_DIR"]) if os.environ.get("REPOS_OUT_DIR") else PSDB / "hpc" / "out"
RAW = PSDB / "harvest_databases" / "raw"
BUNDLES = DATA / "bundles" / "repos"
LIMIT = 0                                   # --limit N: first N rows / packages of each repository (smoke tests only)
MATCH = True                                # --no-match: no identity assertions
ADC_ONLY = ""                               # --adc-only A2H12V928,A22J6853K: only the ADC packages whose folder name ends with one of these
ADC_SKIP = ""                               # --adc-skip A21V5BG5T,...: all ADC packages except these (tests that split the run into 30-minute jobs)


def lim(xs):
    return xs[:LIMIT] if LIMIT else xs


def find_raw(*rels):
    for rel in rels:
        for base in (RAW, DATA / "harvest_databases" / "raw", DATA / "raw"):
            p = base / rel
            if p.exists():
                return p
    raise FileNotFoundError(f"not found under harvest_databases/raw: {rels}")


def manifest_check(raw_dir, relfile):
    """sha256 of a harvested file against harvest_databases/raw/<repo>/manifest.csv. Returns (status, problem or None)."""
    mp = raw_dir / "manifest.csv"
    p = raw_dir / relfile
    if not mp.exists():
        return "no manifest", None
    for r in csv.DictReader(open(mp, encoding="utf-8", newline="")):
        if r["file"] == relfile:
            if r.get("sha256") and digest(p, "sha256") != r["sha256"]:
                return "sha256 differs", f"{relfile}: sha256 differs from the harvest manifest"
            return "sha256 matches the harvest manifest", None
    return "file not in the manifest", None


def dbf_rows(b, enc="cp1252"):
    """(field names, [dict of stripped strings]) of dBase III bytes, deleted records skipped."""
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, pos = [], 32
    while b[pos] != 0x0D:
        fields.append((b[pos:pos + 11].split(b"\0")[0].decode("ascii", "replace"), b[pos + 16]))
        pos += 32
    rows = []
    for i in range(min(nrec, (len(b) - hlen) // rlen)):
        rec = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        if rec[:1] == b"*":
            continue
        off, row = 1, {}
        for name, ln in fields:
            row[name] = rec[off:off + ln].decode(enc, "replace").strip(" \x00")
            off += ln
        rows.append(row)
    return [f[0] for f in fields], rows


# =====================================================================================================================
# 1. NCSCD pedons (Hugelius et al. 2013, ESSDD online supplement)
# =====================================================================================================================
NCSCD_SRC = "src:bolin:ncscd-pedons-hugelius2013"
NCSCD_DIR = "bolin/ncscd-pedons-hugelius2013"
NCSCD_FILE = "Hugelius_etal_2013_ESSDD_OSM.zip"
NCSCD_TXT = "Hugelius_etal_2013_ESSDD_OSM/Hugelius_etal_ESSDD_OSM_pedon_database_20130326.txt"
NCSCD_DBF = "Hugelius_etal_2013_ESSDD_OSM/Hugelius_etal_2013_OSM_ped_locat.dbf"
NCSCD_README = "Hugelius_etal_2013_ESSDD_OSM/read_me.txt"
NCSCD_HEADER = ["Pedon_Id_nr", "Citation", "Profile_ID", "NCSCD_region", "Soil_Order", "Suborder", "Great_Group", "Veg_Class", "Lat", "Long ",
                "Basal_Depth", "Thaw depth when sampling", "SOCC 0-30 cm (kg C m-2)", "SOCC 0-100 cm (kg C m-2)", "SOCC 100-200 cm (kg C m-2)",
                "SOCC 200-300 cm (kg C m-2)", "Geomorphological setting", "Sample_date"]
NCSCD_REGION_ISO = {"Canada": "CA", "Alaska": "US", "USA": "US", "Russia": "RU", "Greenland": "GL", "Svalbard": "SJ", "Sweden": "SE",
                    "Norway": "NO", "Finland": "FI", "Mongolia": "MN", "China": "CN", "Iceland": "IS"}
NCSCD_SOCC = ["SOCC 0-30 cm (kg C m-2)", "SOCC 0-100 cm (kg C m-2)", "SOCC 100-200 cm (kg C m-2)", "SOCC 200-300 cm (kg C m-2)"]
NCSCD_ZERO_REF = "upper part of the O-horizon, litter layer excluded (read_me.txt, definition of the SOCC columns)"


def ncscd(rn):
    C = rn.ctx("ncscd")
    raw_dir = find_raw(NCSCD_DIR).parent
    zpath = find_raw(f"{NCSCD_DIR}/{NCSCD_FILE}")
    status, problem = manifest_check(find_raw("bolin"), f"ncscd-pedons-hugelius2013/{NCSCD_FILE}")
    C.extra["file_check"] = status
    if problem:
        C.extra["manifest_problem"] = problem
    z = zipfile.ZipFile(zpath)
    text, enc = L.decode_bytes(z.read(NCSCD_TXT))
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t"))
    hdr = rows[0]
    assert hdr[:len(NCSCD_HEADER)] == NCSCD_HEADER, f"pedon table header changed: {hdr[:len(NCSCD_HEADER)]}"
    data = [(i + 1, r) for i, r in enumerate(rows[1:], start=1) if any(c.strip() for c in r)]
    C.read["pedon_rows"] = len(data)
    C.extra["text_encoding"] = enc
    readme = L.decode_bytes(z.read(NCSCD_README))[0]
    src, created = add_source(
        rn, "ncscd", NCSCD_SRC, None,
        "Hugelius, G., et al. (2013): A new dataset for estimating soil organic carbon storage down to 3 m depth in the northern circumpolar "
        "permafrost region. Earth System Science Data Discussions, 6, 73-93. Online supplementary material: pedon database "
        "(Hugelius_etal_ESSDD_OSM_pedon_database_20130326.txt) and pedon point shapefile, Bolin Centre / Stockholm University "
        "(https://bolin.su.se/data/ncscd/data/v3/pedons/Hugelius_etal_2013_ESSDD_OSM.zip). DOI not stated in the supplement: UNVERIFIED.",
        2013, "CC-BY-3.0", "read_me.txt of the supplement: 'protected under the Creative Commons Attribution (3.0) license'",
        zpath, f"524 pedons (one row each, no horizons). Loaded: the tab-delimited pedon table as sites + sampling features (pit) with every column "
        f"verbatim in occurrence.extra_as_given; the shapefile (524 points) is used only to cross-check coordinates and values. "
        f"The SOCC columns (kg C m-2 over a depth interval) have no variable in the vocabulary and stay verbatim.",
        handle="https://bolin.su.se/data/ncscd/data/v3/pedons/Hugelius_etal_2013_ESSDD_OSM.zip", is_compilation=1,
        retrieved_on=next((r["retrieved_utc"][:10] for r in csv.DictReader(open(find_raw("bolin") / "manifest.csv", encoding="utf-8"))
                           if r["file"].endswith(NCSCD_FILE)), TODAY))
    if not src:
        C.notes.append("source bundle rejected: NCSCD not loaded")
        return
    C.source_ids.append(src)
    C.extra["source_id"] = src
    # the original citations named in the table
    cites = Counter(r[1].strip() for _, r in data if r[1].strip())
    b0 = Bundle("ncscd_citations", "NCSCD: original citations named in the table", "repos_citations", ["built by hpc/repos_adapter.py"])
    for c, n in sorted(cites.items()):
        b0.add("source_citation", {"citing_source_id": src, "cited_source_id": None, "cited_as_given": c[:1500],
                                   "note": f"'Citation' column of the pedon table: original citation or contributing researcher(s); {n} pedons"})
    rn.load("ncscd", "ncscd_citations", b0)
    C.counts["distinct_citations"] = len(cites)
    # independent second source of the coordinates: the shapefile attribute table
    dbf_by_id = {}
    try:
        _f, drows = dbf_rows(z.read(NCSCD_DBF))
        dbf_by_id = {str(int(float(d["PEDON_ID_N"]))): d for d in drows if d.get("PEDON_ID_N")}
    except Exception as e:                                               # a missing check is reported, not fatal
        C.notes.append(f"shapefile cross-check not possible: {type(e).__name__}: {e}")
    C.extra["dbf_points"] = len(dbf_by_id)
    b = Bundle("ncscd_pedons", "NCSCD (Hugelius et al. 2013 ESSDD supplement): pedons", "pedon_compilation",
               ["built by hpc/repos_adapter.py", "one row per pedon, no horizons: sites and sampling features only (no pseudo-samples)",
                "values and labels verbatim in occurrence.extra_as_given; the SOCC storage columns have no vocabulary variable"])
    new_feats = []
    for n_row, (lineno, r) in enumerate(lim(data), start=1):
        d = {h: (r[i] if i < len(r) else "") for i, h in enumerate(hdr) if h}
        if any(c.strip() for i, c in enumerate(r) if i < len(hdr) and not hdr[i]):
            C.counts["rows_with_text_in_unnamed_columns"] += 1
        pid, prof = d["Pedon_Id_nr"].strip(), d["Profile_ID"].strip()
        loc_s = f"row Pedon_Id_nr={pid} #{lineno}"
        sid, fid = ids.stable("site", "ncscd2013", pid), ids.stable("sf", "ncscd2013", pid)
        lat_s, lon_s = d["Lat"].strip(), d["Long "].strip()
        loc = location_from_coords(lat_s, lon_s)
        if loc is None:
            C.skip("pedon row", 1, "no usable decimal-degree coordinates (the schema needs a site point)")
            C.need("pedon without coordinates", {"pedon": prof, "pedon_id_nr": pid, "Lat": lat_s, "Long": lon_s})
            continue
        lat, lon, unc, acc, basis, crs = loc
        if lat < 0:
            C.skip("pedon row", 1, "Southern Hemisphere (the database covers the Northern Hemisphere permafrost region)")
            continue
        basal = d["Basal_Depth"].strip()
        date_s = d["Sample_date"].strip()
        date = iso_date_any(date_s)
        region = d["NCSCD_region"].strip()
        add_site_sf(b, site_id=sid, sf_id=fid, name=prof or f"NCSCD pedon {pid}", lat=lat, lon=lon, acc=acc, unc=unc, basis=basis,
                    coords=f"{lat_s} {lon_s}", crs=f"{crs}; datum WGS84 (read_me.txt)", sf_type="pit", label=prof or pid, region=region or None,
                    country=NCSCD_REGION_ISO.get(region), date_start=date,
                    depth_zero_ref=NCSCD_ZERO_REF, total_length_m=(float(basal) / 100.0 if PLAIN.match(basal) else None),
                    note=("pedon of the NCSCD compilation; the sampling method is not stated (feature type pit = soil pedon default); "
                          "total_length_m = Basal_Depth (cm) / 100: depth to which the soil was sampled and to which C data exist (read_me.txt)"))
        occ = add_occurrence(b, src, "sampling_feature", fid, loc_s, label=prof or None, lat=lat_s, lon=lon_s, date=date_s or None,
                             extra={h: v for h, v in d.items() if v.strip()}, note=None)
        add_alt_id(b, "sampling_feature", fid, "ncscd_pedon_id_nr", pid, "NCSCD compilation (Hugelius et al. 2013)")
        add_alt_id(b, "sampling_feature", fid, "ncscd_profile_id", prof, "contributing researcher or published source")
        C.counts["pedon_features"] += 1
        for col in NCSCD_SOCC:
            if d[col].strip():
                C.kept_verbatim[col] += 1
        if d["Thaw depth when sampling"].strip():
            C.kept_verbatim["Thaw depth when sampling"] += 1
        if date_s and not date:
            C.counts["sample_dates_not_iso_kept_verbatim"] += 1
        dd = dbf_by_id.get(pid)
        if dd:
            C.counts["shapefile_point_found"] += 1
            if abs(float(dd["LAT"]) - lat) > 1e-4 or abs(float(dd["LONG"]) - lon) > 1e-4:
                C.counts["shapefile_coordinates_differ"] += 1
                b.qc("sampling_feature", fid, "adapter_table_vs_shapefile",
                     f"pedon table says {lat_s} {lon_s}, the shapefile of the same supplement says {dd['LAT']} {dd['LONG']}")
        else:
            C.counts["no_shapefile_point"] += 1
        new = {"sf_id": fid, "lat": lat, "lon": lon, "unc": unc, "ids": [prof] if prof else [], "horizons": [], "values": {}}
        if rn.matcher:
            rn.matcher.cur_order = ORDER_CONST[NCSCD_SRC]
            props = rn.matcher.propose(new)
            for p in props:
                row = rn.con.execute("SELECT total_length_m FROM sampling_feature WHERE sf_id=?", (p["sf_id"],)).fetchone()
                tl = row[0] if row else None
                if basal and PLAIN.match(basal) and tl is not None:
                    if abs(tl - float(basal) / 100.0) <= 0.01:
                        p["evidence"].append("basal_depth_agrees:existing_total_length_m=%g" % tl)
                        if p["confidence"] == "probable" and any(e.startswith("feature_id_match") for e in p["evidence"]):
                            p["confidence"] = "certain"
                    else:
                        p["conflict"] = ((p["conflict"] + "; ") if p["conflict"] else "") + f"basal depth {float(basal) / 100.0:g} m vs existing total length {tl:g} m"
            C.counts["identity_pedons_examined"] += 1
            if props:
                identity_rows(rn, b, "ncscd", new, props)
                C.counts["pedons_with_identity_assertion"] += 1
        rn.consider_spot("ncscd", (fid, pid, lat))
        new_feats.append({"sf_id": fid, "label_as_given": prof or pid, "sf_type_code": "pit", "lat": lat, "lon": lon, "location_uncertainty_m": unc})
    ok = rn.load("ncscd", "ncscd_pedons", b)
    if ok:
        rn.index_features(new_feats, owner_order=ORDER_CONST[NCSCD_SRC])
    if rn.matcher:
        rn.matcher.cur_order = None
    C.extra["sample_level"] = {"sample_records": 0, "pedon_records": C.counts["pedon_features"], "level": "pedon (sampling feature) only: one row per pedon with storage values, no horizons, no samples"}
    C.notes += [
        "the table has one row per pedon (524 rows; the shapefile has 524 points): no horizons, so no samples and no measurements are built",
        "SOCC columns (kg C m-2 over 0-30, 0-100, 100-200, 200-300 cm) are organic-carbon STORAGE per area and depth interval; no variable of "
        "slot_variable.csv holds that (soc_density is a volume density in g/cm3): they stay verbatim in occurrence.extra_as_given",
        "Thaw depth when sampling (cm), Basal_Depth (cm; kept as total_length_m), soil classification (USDA Soil Taxonomy), vegetation class and "
        "geomorphological setting stay verbatim in occurrence.extra_as_given",
        "the shapefile uses -999 for missing values where the text table is empty: the text table is the source of the loaded rows"]
    C.need("variable missing in nomenclature/vocab/slot_variable.csv",
           {"columns": NCSCD_SOCC, "proposal": "soc_stock_per_area (kg C m-2, depth interval stated by the column), organic-carbon storage; "
                                              "the NCSCD supplement defines it from % C and bulk density with the zero depth at the top of the O-horizon",
            "rows_with_a_value": {c: C.kept_verbatim[c] for c in NCSCD_SOCC}})
    C.need("schema cannot hold", {"what": "pedon-level storage values without a sample or interval",
                                  "detail": "a measurement subject is a sample, interval, sampling feature or aggregate: a sampling-feature measurement could carry them once a variable exists"})


def verify_ncscd(rn):
    res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
    recs = rn.spot.get("ncscd", [])
    if not recs:
        return res
    z = zipfile.ZipFile(find_raw(f"{NCSCD_DIR}/{NCSCD_FILE}"))
    _f, drows = dbf_rows(z.read(NCSCD_DBF))
    by = {str(int(float(d["PEDON_ID_N"]))): d for d in drows if d.get("PEDON_ID_N")}
    for fid, pid, lat in recs:
        row = rn.con.execute("SELECT s.lat, s.lon FROM sampling_feature f JOIN site s ON s.site_id=f.site_id WHERE f.sf_id=?", (fid,)).fetchone()
        res["checked"] += 1
        dd = by.get(pid)
        if row is None:
            res["failed"].append({"sf_id": fid, "problem": "not in database"})
            continue
        if dd is None:
            res["checked"] -= 1                                          # no point in the shapefile to compare with
            continue
        ok = abs(float(dd["LAT"]) - row[0]) < 1e-4 and abs(float(dd["LONG"]) - row[1]) < 1e-4
        ex = {"pedon_id_nr": pid, "database": [row[0], row[1]], "shapefile": [dd["LAT"], dd["LONG"]]}
        res["passed"] += bool(ok)
        if not ok:
            res["failed"].append(ex)
        res["examples"].append(ex)
    return res


# =====================================================================================================================
# 2. biosamples: ENA BioSamples, MG-RAST search results, GBIF dataset lists
# =====================================================================================================================
ENA_SRC = "src:ena:permafrost_samples"
MGRAST_SRC = "src:mgrast:permafrost_searches"
# (source-complete review, 2026-10-27, repository_005) widened: 'Permafrost MAG16', '... Lowland Region MAGs', 'MISAG Single Amplified Genome', MIxS package MIMAG,
# binner names (maxbin2.071_sub, metabat.119) and a bin in the ALIAS ('Kolyma_..._Bin08_7.2m', 'S6_bin.4'): 271 + 109 bins had slipped through
ENA_DERIVED = re.compile(r"_bin_?\d|\bbin[._ -]?\d+|\bMAGs?\d*\b|metagenome[- ]assembled|\bSAGs?\d*\b|\bMISAG\b|\bMIMAG\b|single amplified genome|"
                         r"maxbin|metabat|concoct|_bin\.\d", re.I)
MISSING_TEXT = re.compile(r"^(missing|not applicable|not collected|not provided|not available|unknown|na|n/a|none|null|-)\b", re.I)
# (source-complete review, 2026-10-27, repository_005) record-level scope screen of the ENA search result. The whole search result had been admitted on the
# source-level keyword match; these rules read the record's own material, isolation source, scientific name, title, alias and description.
# A record they place outside the scope is loaded as before and tagged '[scope:out:<kind>: reason]' in sample.note (hpc/scope_check.py reads
# the tag; nothing is deleted). Checked against the reviewer's adjudication of the 9,985 samples (R05_ena_adjudication.tsv).
ENA_ENV_TAXON = re.compile(r"metagenome|uncultured|unidentified|unclassified|environmental|^(bacteria|archaea|eukaryota|fungi|organism|root|synthetic construct)$", re.I)
ENA_CULTURE = re.compile(r"cultured|\bculture\b|\bisolate[sd]?\b|isolated (from|form)|\bstrain\b|microbe sample|specimen|draft genome|genome sequenc|pathogen:", re.I)
ENA_NON_PF = re.compile(r"\bnon[- ]?permafrost\b", re.I)
ENA_PLANT_MAT = re.compile(r"^(leaf|leaves|root|roots|plant|plant tissue|shoot|stem|needles?|moss tissue|lichen thallus)\b", re.I)
ENA_PLANT_SCI = re.compile(r"^(endophyte|plant|phyllosphere|leaf|root) metagenome$", re.I)
ENA_PLANT_TITLE = re.compile(r"(^|[_ ])(leaf|root|rhizosphere)[_ ]", re.I)
ENA_CRYOPEG = re.compile(r"cryopeg", re.I)
ENA_GROUND_ICE = re.compile(r"massive ice|ice[- ]wedge|ground ice|segregated ice|buried ice|pingo ice|yedoma", re.I)
# decision of the authors, 2026-10-27 (E): field samples only; lab incubations, microcosms and post-experiment subsamples are out. The initial state of an experiment
# ('Pre_incubation', '0 day incubation', 'Day 0 sample', 'Initial ...') is the field sample and stays, unless its own text says incubated / treated
ENA_EXPERIMENT = re.compile(r"incubat|microcosm|mesocosm|chemostat|post[-_ ]?experiment|\bq?SIP\b|qSIP|inocul|spiked|\bleachate\b|seawater \+ permafrost|"
                            r"\bday ?\d+ sample|\bsetup sample|_add\b|\badd PFOA|treated\b|\btreatment\b", re.I)
ENA_INITIAL = re.compile(r"pre[-_ ]?incubation|\b0 day incubation|\bday 0 sample|^setup sample|\binitial\b|\bfield sample\b", re.I)
ENA_POST = re.compile(r"post[-_ ]?(incubation|experiment)|incubated|microcosm|chemostat|\btreated\b|inocul|spiked|leachate|seawater \+ permafrost|\bq?SIP\b|qSIP", re.I)
ENA_WATER_MAT = re.compile(r"\b(fresh ?water|surface water|lake water|pond water|river water|stream water|spring water|melt ?water|water surface|water|snow|"
                           r"(lake|river|freshwater|spring|water-body-derived|sea) ice|pingo_water|brine)\b", re.I)
ENA_SEA = re.compile(r"\bsea ?water\b|brackish water|seawater metagenome|marine metagenome|\bsea ice\b", re.I)
ENA_WATER_SCI = re.compile(r"^(freshwater|aquatic|pond|lake water|seawater|marine|snow|ice|brine|cold spring|hot springs|groundwater|viral) metagenome$", re.I)
ENA_LAKE = re.compile(r"\b(lake|lakes|pond|ponds|lagoon|lacustrine|epilimnion|hypolimnion|oxycline)\b|\blake\w*|th?e?mokarst lake", re.I)
ENA_GROUND = re.compile(r"permafrost|soil|peat|cryosol|active layer|yedoma|tunnel|deposit|horizon|palsa", re.I)


def _ena_txt(r, *ks):
    return " | ".join(r[k].strip() for k in ks if (r.get(k) or "").strip() and not MISSING_TEXT.match(r[k].strip()))


def ena_is_derived(r):
    """ (source-complete review, 2026-10-27) a genome-bin record (MAG / SAG): title, alias or description."""
    return any(ENA_DERIVED.search(r.get(k) or "") for k in ("sample_title", "sample_alias", "description"))


def ena_search_word_hit(r, terms):
    """ (source-complete review, 2026-10-27) True when a search word occurs in a searched field, 'pingo' as a whole word ('Riverbed_pingo', not 'Eosalpingogaster',
    'Salpingoeca' or lake 'Espingo': the API search was a substring search, *pingo*)."""
    text = " | ".join(r.get(k) or "" for k in ("environment_biome", "environment_feature", "environment_material", "broad_scale_environmental_context",
                                               "local_environmental_context", "environmental_medium", "isolation_source", "sample_title", "description", "sample_alias"))
    if not terms:
        return True
    if any(re.search(re.escape(t.replace("+", " ")), text, re.I) for t in terms if t.lower() != "pingo"):
        return True                                                        # another search word (substring search, as the archive's: 'ppermafrost' typo)
    return bool(re.search(r"(?<![a-z])pingos?(?![a-z])", text, re.I))


def ena_scope(r, terms=()):
    """(source-complete review, 2026-10-27, repository_005) (kind, reason, class) of a BioSample record that is not a field sample of frozen ground, or None (in scope).
    kind is the scope_check tag kind (water, lake, marine, other). Order: non-permafrost, false search hit, isolates / organisms, plants, laboratory
    experiments (decision E), cryopeg brine (kept, decision E), water / ice / snow of water bodies (melt of ground ice kept), sea water, lake / pond / lagoon
    sediment (a lake sediment in the Vault Creek permafrost tunnel is kept: frozen ancient lake deposits)."""
    title = _ena_txt(r, "sample_title", "sample_alias", "description")
    mat = _ena_txt(r, "environment_material", "environmental_medium") or _ena_txt(r, "isolation_source")
    iso = _ena_txt(r, "isolation_source")
    feat = _ena_txt(r, "environment_feature", "local_environmental_context", "environment_biome", "broad_scale_environmental_context")
    sci = (r.get("scientific_name") or "").strip()
    alltext = " | ".join((title, mat, iso, feat, sci))
    if ENA_NON_PF.search(iso) or ENA_NON_PF.search(mat) or ENA_NON_PF.search(r.get("sample_title") or ""):
        return "other", "the record says non-permafrost", "non_permafrost"
    if not ena_search_word_hit(r, terms):
        return "other", "false hit of the archive search: the search word occurs only inside another word", "false_hit"
    if sci and not ENA_ENV_TAXON.search(sci):
        if ENA_CULTURE.search(title) or ENA_CULTURE.search(iso):
            return "other", f"isolate or culture of {sci}, not a ground sample", "culture"
        return "other", f"sample of one organism ({sci}), not a ground sample", "organism"
    if re.search(r"\bculture\b|cultured", title, re.I):
        return "other", "culture, not a ground sample", "culture"
    if ENA_PLANT_MAT.match(mat) or ENA_PLANT_SCI.match(sci) or (sci.lower() == "rhizosphere metagenome" and ENA_PLANT_TITLE.search(title + " ")):
        return "other", f"plant material ({mat or sci})", "plant"
    own = title + " | " + iso
    if ENA_EXPERIMENT.search(own) and (ENA_POST.search(own) or not ENA_INITIAL.search(own)):
        return "other", "laboratory incubation, microcosm or experiment subsample (PI 2026-10-27)", "experiment"
    if ENA_CRYOPEG.search(alltext):
        return None                                                        # decision of the authors, 2026-10-27 (E): cryopeg brine stays
    if re.search(r"\bsea ?water sample\b", title, re.I):
        return "marine", "sea water (sample title)", "sea"
    if ENA_WATER_MAT.search(mat) and not re.search(r"sediment", mat, re.I) and not ENA_GROUND.search(mat):
        if ENA_GROUND_ICE.search(feat) or ENA_GROUND_ICE.search(mat):
            return None                                                    # melt water of ground ice (massive ice, ice wedge)
        if ENA_SEA.search(mat) or ENA_SEA.search(sci):
            return "marine", f"sea or brackish water ({mat[:60]})", "sea"
        return "water", f"water, ice or snow of a water body ({mat[:60]})", "water"
    if not mat and ENA_WATER_SCI.match(sci):
        return ("marine", f"sea water ({sci})", "sea") if ENA_SEA.search(sci) else ("water", f"water ({sci})", "water")
    if ENA_WATER_SCI.match(sci) and ENA_LAKE.search(feat) and not ENA_GROUND.search(mat):
        return "lake", f"material of a lake or pond ({(mat or sci)[:40]}; {feat[:40]})", "lake"
    if (re.search(r"sediment", mat, re.I) or re.search(r"sediment metagenome", sci, re.I)) and not re.search(r"^(soil|peat|permafrost|terrestrial) metagenome$", sci, re.I):
        if ENA_LAKE.search(mat) or ENA_LAKE.search(feat) or ENA_LAKE.search(title):
            if re.search(r"tunnel", alltext, re.I):
                return None
            return "lake", f"lake, pond or lagoon sediment ({(mat or sci)[:60]})", "lake_sediment"
    if ENA_LAKE.search(mat) and not ENA_GROUND.search(mat):
        return "lake", f"lake or pond ({mat[:60]})", "lake"
    if not mat and ENA_LAKE.search(title) and not ENA_GROUND.search(title) and re.search(r"freshwater|aquatic|viral", sci, re.I):
        return "lake", f"lake or pond ({title[:60]})", "lake"
    return None


# (source-complete review, 2026-10-27, repository_005) longitude sign against the record's own country: 175 records lost the W sign (PRJEB42267 'Greenland' at 50 E in
# Komi, PRJEB8005 / PRJEB3968 'USA' at 149 E, PRJEB102566 'Canada' at 77 E ...). Rough boxes; the sign is changed only when the point lies outside
# the country as given and inside it with the other sign
ENA_COUNTRY_BOX = {"usa": [(18.0, 72.0, -180.0, -60.0), (50.0, 56.0, 170.0, 180.0)], "united states of america": [(18.0, 72.0, -180.0, -60.0), (50.0, 56.0, 170.0, 180.0)],
                   "canada": [(41.0, 84.0, -141.5, -52.0)], "greenland": [(59.0, 84.0, -74.0, -10.0)], "iceland": [(63.0, 67.0, -25.0, -13.0)],
                   "russia": [(41.0, 82.5, 19.0, 180.0), (64.0, 72.0, -180.0, -168.0)], "china": [(18.0, 54.0, 73.0, 135.0)], "mongolia": [(41.0, 52.5, 87.0, 120.0)],
                   "svalbard": [(74.0, 81.0, 10.0, 35.0)], "norway": [(57.0, 71.5, 4.0, 31.5), (74.0, 81.0, 10.0, 35.0)], "sweden": [(55.0, 69.5, 10.5, 24.5)],
                   "finland": [(59.5, 70.5, 20.0, 32.0)]}


def ena_country(text):
    return (text or "").split(":")[0].strip().lower()


def _in_country(c, lat, lon):
    return any(a <= lat <= b and w <= lon <= e for a, b, w, e in ENA_COUNTRY_BOX.get(c, ()))


def ena_lon_sign_fix(lat, lon, country, neighbours=None):
    """ (source-complete review, 2026-10-27) (new lon, why) when the longitude sign contradicts the record's own country (or, for a record without a country, the one
    country that records of OTHER studies at the same place give: PRJEB4022 at 63.878 N 149.252 'E' = Eight Mile Lake, Healy, where PRJEB3968 /
    PRJEB8005 say USA) and the other sign puts the point inside that country; else None."""
    c = ena_country(country)
    why = f"the record's country is {country.split(':')[0].strip()!r}"
    if c not in ENA_COUNTRY_BOX and neighbours:
        cs = {x for x in neighbours if x in ENA_COUNTRY_BOX}
        if len(cs) == 1:
            c = cs.pop()
            why = f"no country in the record; records of other studies within 0.05 deg latitude and 0.1 deg longitude (either sign) give {c!r}"
    if c not in ENA_COUNTRY_BOX or _in_country(c, lat, lon) or not _in_country(c, lat, -lon):
        return None
    return -lon, why


def _num_rx(x):
    s = f"{x:g}"
    if "." in s:
        a, b = s.split(".")
        return rf"{a}[.,_]{b}0*"
    return rf"0*{s}(?:[.,]0+)?"


def ena_depth_unit_evidence(r, nums):
    """ (source-complete review, 2026-10-27) 'cm' / 'm' when the record's own title, alias or description writes its depth number(s) with a unit: the same numbers with 'cm'
    or 'm' ('...HR.30.40.cm' for depth '30-40'; '9m_C_Initial' for '-9'), or the numbers x 100 with 'cm' (depth '6,07', title '607-647cm': metres).
    None when no such text, or when the texts disagree."""
    text = " ".join((r.get(k) or "") for k in ("sample_title", "sample_alias", "description"))
    if not nums or not text.strip():
        return None
    got = set()
    for scale, unit_if in ((1.0, None), (100.0, "m")):
        xs = [abs(v) * scale for v in nums]
        if any(abs(x - round(x, 6)) > 1e-6 for x in xs):
            continue
        pat = (r"(?<!\d)(?<!\d[.,])" + r"\s*(?:-|to|_|\.)\s*".join(_num_rx(round(x, 6)) for x in xs)
               + r"(?:\s*(?:-|to|_|\.)\s*\d+(?:[.,]\d+)?)?[\s_.]*(cm|m)(?![a-z])")
        for m in re.finditer(pat, text, re.I):
            u = m.group(1).lower()
            if unit_if is None:
                got.add(u)
            elif u == "cm":
                got.add(unit_if)
    return got.pop() if len(got) == 1 else None


DEPTH_COMMA_RX = re.compile(r"^\s*-?\d+,\d+\s*(?:(?:-|–|—|to)\s*-?\d+,\d+\s*)?(?:cm|mm|m|meters?|metres?)?\s*$", re.I)


def depth_numbers(text):
    """ (source-complete review, 2026-10-27) (numbers, unit, decimal comma?) of a depth text, or None."""
    t = (text or "").strip()
    comma = bool(DEPTH_COMMA_RX.match(t))
    pd = parse_depth_text(t.replace(",", ".") if comma else t)
    if pd is None:
        return None
    return [x for x in pd[:3] if x is not None], pd[3], comma
UNIT_WORDS = {"cm": "cm", "mm": "mm", "m": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m"}
DEPTH_RANGE_RX = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(-?\d+(?:\.\d+)?)\s*(cm|mm|m|meters?|metres?)?\s*$", re.I)
DEPTH_ONE_RX = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(cm|mm|m|meters?|metres?)?\s*$", re.I)
CHUNK_ROWS = 1000


def parse_depth_text(s):
    """(top, bottom, value, unit) from a MIxS 'depth' text ('0-0.05', '1-93 cm', '30 cm', '-3'). unit None = no unit written (the MIxS
    depth field is defined in metres). None when the text is not a number or a range ('surface', '< 5 cm', 'not collected')."""
    t = (s or "").strip()
    m = DEPTH_RANGE_RX.match(t)
    if m:
        u = m.group(3)
        return float(m.group(1)), float(m.group(2)), None, UNIT_WORDS.get(u.lower()) if u else None
    m = DEPTH_ONE_RX.match(t)
    if m:
        u = m.group(2)
        return None, None, float(m.group(1)), UNIT_WORDS.get(u.lower()) if u else None
    return None


def bio_depth(b, src, C, sid, occ, text, qc_kind="sample", rec=None, study_unit=None, study_big=False):
    """Depth position of a biosample from its depth text. Returns True when a position was added.
    (source-complete review, 2026-10-27, repository_005) rec = the ENA record (its title / alias / description can state the unit or the depth), study_unit = the unit
    the records of the study state for their depth numbers (ena_study_depth_units), study_big = the study has a unitless depth above 10 (the unit
    of the whole study is in doubt, not only of its values above 10). Decimal commas ('6,07') are read as decimal points. A negative depth whose
    record states the same number with a unit as a depth ('9m_C_Initial', '9 m control') is that depth below the surface."""
    t = (text or "").strip()
    comma = bool(DEPTH_COMMA_RX.match(t))
    pd = parse_depth_text(t.replace(",", ".") if comma else t)
    if pd is None:
        if t and not MISSING_TEXT.match(t):
            C.counts["depth_text_not_numeric_kept_verbatim"] += 1
        return False
    top, bot, val, unit = pd
    explicit = unit is not None
    basis = "as_given" if explicit else "inferred"
    deriv = None if explicit else "no unit written in the record; the MIxS 'depth' field is defined in metres"
    note = None if explicit else "unit assumed from the MIxS field definition (metres)"
    nums = [x for x in (top, bot, val) if x is not None]
    own = ena_depth_unit_evidence(rec, nums) if (rec is not None and not explicit) else None
    if comma:
        C.counts["depth_decimal_comma_read_as_point"] += 1
        note = ((note + "; ") if note else "") + f"decimal comma: {t!r} read as {t.replace(',', '.')!r} (SC 2026-10-27)"
    if any(x < 0 for x in nums) and rec is not None:
        ev = ena_depth_unit_evidence(rec, [abs(x) for x in nums])
        if ev:
            # (SC) '-9' with '9m_C_Initial' / '9 m control' (CRREL tunnel, PRJEB51405): 9 m below the surface written with a minus
            top, bot, val = (abs(top) if top is not None else None), (abs(bot) if bot is not None else None), (abs(val) if val is not None else None)
            if top is not None and bot is not None and top > bot:
                top, bot = bot, top
            unit, basis = ev, "derived"
            deriv = f"depth {t!r} is negative; the record's title / alias / description gives the same number in {ev} as the sample depth: read as {ev} below the surface"
            note = ((note + "; ") if note else "") + "sign of the depth dropped (SC 2026-10-27)"
            C.counts["depth_negative_sign_dropped_title_states_the_depth"] += 1
            explicit = True
    if not explicit and (own or study_unit):
        u_ = own or study_unit
        unit, basis = u_, "inferred"
        deriv = (f"no unit in the depth field; the record's own title / alias / description writes this depth in {u_}" if own else
                 f"no unit in the depth field; the other records of the study write their depths in {u_} (title / alias / description)")
        note = ((note.replace("unit assumed from the MIxS field definition (metres)", "").strip("; ") + "; ") if note else "") + f"unit {u_} (SC 2026-10-27)"
        note = note.strip("; ") or None
        C.counts[f"depth_unit_from_the_records_text:{u_}"] += 1
        explicit = True
    ok = add_depth(b, src, sample_id=sid, top=top, bottom=bot, value=val, occ=occ, unit=unit or "m", basis=basis, derivation=deriv, note=note)
    if not ok:
        C.counts["depth_not_loaded_top_gt_bottom"] += 1
        b.qc(qc_kind, sid, "position_order", f"depth text {text!r}: upper value above lower value, no position loaded; the text is in the occurrence")
        return False
    C.counts["depth_positions"] += 1
    if not explicit:
        C.counts["depth_unit_not_written_metres_assumed_by_MIxS"] += 1
        if nums and max(abs(x) for x in nums) > 10:
            C.counts["depth_unitless_over_10_m_probably_cm"] += 1
            b.qc(qc_kind, sid, "depth_unit_doubtful", f"depth {text!r} has no unit; read as metres (MIxS) it is more than 10 m, which for a soil or permafrost sample is "
                 "more likely centimetres: the position is loaded in metres as written, check before use")
        elif study_big:
            # (SC) the unit is a property of the study: its other values above 10 put these small values on the same (probably cm) scale
            C.counts["depth_unitless_study_has_values_over_10_unit_doubtful"] += 1
            b.qc(qc_kind, sid, "depth_unit_doubtful", f"depth {text!r} has no unit; other records of the same study have unitless depths above 10, so the study's unit is "
                 "probably centimetres: the position is loaded in metres as written, check before use (SC 2026-10-27)")
    if any(x is not None and x < 0 for x in (top, bot, val)):
        C.counts["depth_negative_sign_as_written"] += 1
        if rec is not None:
            b.qc(qc_kind, sid, "depth_negative_sign", f"depth text {text!r} holds a negative number and the record states no depth to read it as: kept as written (SC 2026-10-27)")
    return True


def ena_study_depth_units(rows):
    """ (source-complete review, 2026-10-27) ({study: unit}, {study with a unitless depth above 10}) from the records of each study that has an accession: a unit when every
    record whose own text states the unit of its depth number agrees (at least one record). Records without a study are judged one by one."""
    ev, vals = defaultdict(set), defaultdict(list)
    for r in rows:
        st = (r.get("study_accession") or "").strip()
        dn = depth_numbers(r.get("depth"))
        if not st or dn is None or dn[1] is not None or not dn[0]:
            continue
        vals[st] += [abs(x) for x in dn[0]]
        u = ena_depth_unit_evidence(r, dn[0])
        if u:
            ev[st].add(u)
    units = {st: next(iter(us)) for st, us in ev.items() if len(us) == 1}
    # one scale for the study: a value above 10 and no non-zero value below 1 (2.5 / 7.5 beside 12.5 / 17.5 are centimetres too, 0.23 beside 43 is not)
    big = {st for st, v in vals.items() if st not in units and max(v) > 10 and min((x for x in v if x > 0), default=1.0) >= 1.0}
    return units, big


def ena_swapped_studies(rows):
    """ (source-complete review, 2026-10-27) studies whose 'depth' and 'elevation' fields are swapped (PRJEB4022: depth '700' in every record = the site altitude,
    elevation 0.1-0.6 = the sample depth, aliases 'Ex2H30', 'Mi7H51'): one depth text for the whole study, above 50, and elevations all <= 10 m
    with at least two distinct values."""
    dep, ele = defaultdict(set), defaultdict(set)
    for r in rows:
        st = (r.get("study_accession") or "").strip()
        if st:
            dep[st].add((r.get("depth") or "").strip())
            ele[st].add((r.get("elevation") or "").strip())
    out = set()
    for st, ds in dep.items():
        es = {float(e) for e in ele[st] if PLAIN.match(e)}
        if len(ds) == 1 and PLAIN.match(next(iter(ds))) and float(next(iter(ds))) > 50 and len(es) >= 2 and len(es) == len(ele[st]) and max(es) <= 10:
            out.add(st)
    return out


def ena_depth_is_elevation(r):
    """ (source-complete review, 2026-10-27) the 'depth' field repeats the elevation (Tree of Life METSED records: depth '506', elevation '504.0'): a unitless depth of 50
    or more within max(2, 5 %) of the record's elevation."""
    d, e = (r.get("depth") or "").strip(), (r.get("elevation") or "").strip()
    if not (PLAIN.match(d) and PLAIN.match(e)):
        return False
    dv, ev = float(d), float(e)
    return dv >= 50 and abs(dv - ev) <= max(2.0, 0.05 * abs(ev))


def collection_date(s):
    d = iso_date_any(s)
    return d


def ena(rn):
    C = rn.ctx("biosamples.ena")
    csv.field_size_limit(10 ** 9)
    raw_dir = find_raw("ena")
    p = raw_dir / "samples_permafrost.tsv"
    status, problem = manifest_check(raw_dir, "samples_permafrost.tsv")
    C.extra["file_check"] = status
    if problem:
        C.extra["manifest_problem"] = problem
    mrow = next((r for r in csv.DictReader(open(raw_dir / "manifest.csv", encoding="utf-8", newline="")) if r["file"] == "samples_permafrost.tsv"), {})
    rows = list(csv.DictReader(open(p, encoding="utf-8", newline=""), delimiter="\t"))
    C.read["rows"] = len(rows)
    url = mrow.get("url") or "https://www.ebi.ac.uk/ena/portal/api/search?result=sample"
    terms = sorted(set(re.findall(r'(?:%22|")%2A([^%"]+?)%2A', url)))
    src, created = add_source(
        rn, "biosamples.ena", ENA_SRC, None,
        "European Nucleotide Archive (ENA), EMBL-EBI: BioSample records found by the ENA Portal API search (result=sample) for the words "
        f"{', '.join(t.replace('+', ' ') for t in terms) or 'permafrost, yedoma, ice wedge'} in the environment, title, description and alias fields; "
        f"retrieved {mrow.get('retrieved_utc', '')[:10]}. {url[:160]}...", 2026,
        None, "no licence field in the harvested table; the records are INSDC (ENA / NCBI / DDBJ) public records, the terms of use of the INSDC apply "
        "(not checked against the ENA terms page: UNVERIFIED)", p,
        "22,595 ENA BioSample records. Loaded as samples (material MAT_BIO_SUB, sample_kind field_sample): records with decimal-degree coordinates in the "
        "Northern Hemisphere. Records that are genome-bin entries (title '..._bin_N', 'MAG ...') are NOT samples: they are kept as occurrences and "
        "external records of the sampling feature of their location. Records without coordinates or in the Southern Hemisphere are not loaded "
        "(listed in hpc/out/repos_biosamples_unlocated.csv). Sequences are never copied: only accession numbers.",
        handle=url, source_type="database", retrieved_on=(mrow.get("retrieved_utc") or "")[:10] or None, is_compilation=1)
    if not src:
        C.notes.append("source bundle rejected: ENA not loaded")
        return
    C.source_ids.append(src)
    C.extra["source_id"] = src
    unlocated = []
    sites_seen = set()
    new_feats = []
    # (source-complete review, 2026-10-27, repository_005) study-level facts: depth unit stated by the records, depth / elevation swap, countries by place (longitude sign)
    study_unit, study_big = ena_study_depth_units(rows)
    swapped = ena_swapped_studies(rows)
    C.extra["studies_with_depth_and_elevation_swapped"] = sorted(swapped)
    C.extra["studies_whose_records_state_the_depth_unit"] = dict(sorted(study_unit.items()))
    place_cty = defaultdict(set)                                             # (lat 0.05 deg, |lon| 0.1 deg cell) -> {(study, country)}
    for r in rows:
        try:
            la_, lo_ = float(r["lat"]), float(r["lon"])
        except ValueError:
            continue
        if ena_country(r["country"]) in ENA_COUNTRY_BOX:
            place_cty[(round(la_ / 0.05), round(abs(lo_) / 0.1))].add((r["study_accession"].strip(), ena_country(r["country"]), la_, abs(lo_)))

    def neighbours(la_, lo_, study):
        ks = [(round(la_ / 0.05) + i, round(abs(lo_) / 0.1) + j) for i in (-1, 0, 1) for j in (-1, 0, 1)]
        return [c_ for k_ in ks for st_, c_, a_, o_ in place_cty.get(k_, ()) if st_ != study and abs(a_ - la_) <= 0.05 and abs(o_ - abs(lo_)) <= 0.1]
    for c0 in range(0, len(lim(rows)), CHUNK_ROWS):
        chunk = lim(rows)[c0:c0 + CHUNK_ROWS]
        b = Bundle(f"ena_{c0 // CHUNK_ROWS:03d}", f"ENA BioSample records {c0}-{c0 + len(chunk) - 1}", "biosample_table",
                   ["built by hpc/repos_adapter.py", "samples carry location, depth, date, material as given and the accession numbers as identifiers",
                    "genome-bin records are occurrences and external records of the sampling feature, never samples"])
        for k, r in enumerate(chunk, start=c0 + 1):
            acc = r["sample_accession"].strip()
            loc_s = f"row sample_accession={acc} #{k}"
            lat_s, lon_s = r["lat"].strip(), r["lon"].strip()
            if not lat_s or not lon_s:
                C.skip("record", 1, "no coordinates (the schema needs a site point)")
                unlocated.append({"accession": acc, "study": r["study_accession"], "title": r["sample_title"], "country": r["country"], "reason": "no coordinates"})
                continue
            loc = location_from_coords(lat_s, lon_s)
            if loc is None:
                C.skip("record", 1, "coordinates are not decimal degrees")
                unlocated.append({"accession": acc, "study": r["study_accession"], "title": r["sample_title"], "country": r["country"], "reason": f"lat/lon {lat_s} {lon_s}"})
                continue
            lat, lon, unc, acc_cls, basis, crs = loc
            if lat < 0:
                C.skip("record", 1, "Southern Hemisphere (the database covers the Northern Hemisphere permafrost region)")
                unlocated.append({"accession": acc, "study": r["study_accession"], "title": r["sample_title"], "country": r["country"], "reason": "Southern Hemisphere"})
                continue
            country = r["country"].strip()
            locality = country.split(":", 1)[1].strip() if ":" in country else ""
            sid, fid = ids.stable("site", "ena", lat_s, lon_s), ids.stable("sf", "ena", lat_s, lon_s)
            study = r["study_accession"].strip()
            lon_fix = ena_lon_sign_fix(lat, lon, country, None if ena_country(country) in ENA_COUNTRY_BOX else neighbours(lat, lon, study))
            if sid not in sites_seen:
                sites_seen.add(sid)
                elev = r["elevation"].strip()
                site_elev, elev_note = (float(elev) if PLAIN.match(elev) else None), "as given in the 'elevation' field (MIxS: metres)"
                if study in swapped and PLAIN.match(r["depth"].strip()):
                    # (source-complete review, 2026-10-27) PRJEB4022: the 'depth' field holds the site altitude, the 'elevation' field the sample depth
                    site_elev, elev_note = float(r["depth"].strip()), ("the record's 'depth' field (the same in every record of the study; 'elevation' holds "
                                                                       "the sample depth: the two fields are swapped, SC 2026-10-27)")
                elif site_elev is not None:
                    elev_note += "; of the first record at these coordinates (each record's own elevation is in occurrence.elevation_as_given)"
                lat_l, lon_l = lat, lon
                snote = "locality of one or more ENA BioSample records with the same coordinates; the point is the coordinate pair as given"
                if lon_fix:
                    lon_l = lon_fix[0]
                    snote = (f"locality of one or more ENA BioSample records with the same coordinates; LONGITUDE SIGN CHANGED: {lon_s} -> {lon_fix[0]:g} "
                             f"({lon_fix[1]}; the point lies in that country only with the other sign; SC 2026-10-27)")
                    C.counts["ena_sites_longitude_sign_changed_from_the_country"] += 1
                add_site_sf(b, site_id=sid, sf_id=fid, name=f"{locality or country or 'ENA samples'} ({lat_s} {lon_s})", lat=lat_l, lon=lon_l, acc=acc_cls, unc=unc,
                            basis=basis, coords=f"{lat_s} {lon_s}",
                            crs=f"{crs} (ENA 'lat' and 'lon' fields; datum not stated)" + ("; longitude sign changed from the country (SC 2026-10-27)" if lon_fix else ""),
                            sf_type="grab_locality", label=f"{lat_s} {lon_s}", region=country or None,
                            surface_elevation_m=site_elev, elevation_datum=(elev_note if site_elev is not None else None), note=snote)
                if lon_fix:
                    b.qc("sampling_feature", fid, "adapter_longitude_sign", f"longitude {lon_s} as given lies outside the country; {lon_fix[1]}: stored as {lon_fix[0]:g} (SC 2026-10-27)")
                new_feats.append({"sf_id": fid, "label_as_given": f"{lat_s} {lon_s}", "sf_type_code": "grab_locality", "lat": lat_l, "lon": lon_l, "location_uncertainty_m": unc})
            if lon_fix:
                C.counts["ena_records_longitude_sign_changed_from_the_country"] += 1
            extra = {h: v for h, v in r.items() if (v or "").strip()}
            title, alias = r["sample_title"].strip(), r["sample_alias"].strip()
            derived = ena_is_derived(r)                                    # (source-complete review, 2026-10-27) title, alias or description
            if derived:
                C.counts["genome_bin_records_attached_to_sampling_feature"] += 1
                add_occurrence(b, src, "sampling_feature", fid, loc_s, label=title or alias or acc, lat=lat_s, lon=lon_s, date=r["collection_date"].strip() or None,
                               extra=extra, note="ENA BioSample record of a genome bin (MAG / SAG): a derived data product, not a physical sample")
                add_external(b, src, sf_id=fid, archive="ENA", accession_type="biosample", accession=acc, url=f"https://www.ebi.ac.uk/ena/browser/view/{acc}",
                             content="BioSample record of a genome bin (MAG / SAG) derived from a metagenome of this locality; not a physical sample",
                             standard="INSDC BioSample (MIxS-style attributes)")
                continue
            smp = ids.stable("smp", "ena", acc)
            mat = next((r[k_].strip() for k_ in ("environment_material", "isolation_source", "scientific_name") if r[k_].strip() and not MISSING_TEXT.match(r[k_].strip())), None)
            cdate = collection_date(r["collection_date"])
            scope_ = ena_scope(r, terms)                                   # (source-complete review, 2026-10-27) record-level scope screen
            snote = ("ENA BioSample of an environmental or isolate sample; material type MAT_BIO_SUB because the record describes the material "
                     "sampled for sequencing; the parent field sample (core, pit) is not identified in the record")
            if scope_:
                snote += f" [scope:out:{scope_[0]}: {scope_[1]} (SC 2026-10-27)]"
                C.counts[f"ena_samples_tagged_out_of_scope:{scope_[2]}"] += 1
            elif ENA_CRYOPEG.search(" ".join(r[k_] for k_ in ("environment_material", "isolation_source", "environment_feature", "sample_title", "description"))):
                snote += "; cryopeg brine: kept (PI 2026-10-27, E)"
                C.counts["ena_cryopeg_brine_samples_kept"] += 1
            elif ENA_EXPERIMENT.search(title + " | " + r["description"] + " | " + r["isolation_source"]):
                snote += "; initial state of a laboratory experiment (pre-incubation / day 0): the field sample, kept (PI 2026-10-27, E)"
                C.counts["ena_experiment_initial_samples_kept"] += 1
            b.add("sample", {"sample_id": smp, "label": title or alias or acc, "sf_id": fid, "sample_kind": "field_sample", "material_type_code": "MAT_BIO_SUB",
                             "material_as_given": mat, "physical_status": "unknown", "existence_evidence": "listed_in_dataset", "collection_date": cdate,
                             "note": snote})
            occ = add_occurrence(b, src, "sample", smp, loc_s, label=title or alias or acc, lat=lat_s, lon=lon_s, elev=r["elevation"].strip() or None,
                                 date=r["collection_date"].strip() or None, extra=extra)
            add_alt_id(b, "sample", smp, "ena_biosample", acc, "ENA / INSDC BioSample")
            if r["secondary_sample_accession"].strip():
                add_alt_id(b, "sample", smp, "ena_secondary_accession", r["secondary_sample_accession"].strip(), "ENA / INSDC")
            if alias and alias != acc:
                add_alt_id(b, "sample", smp, "ena_sample_alias", alias, "submitter")
            add_external(b, src, sample_id=smp, archive="ENA", accession_type="biosample", accession=acc, url=f"https://www.ebi.ac.uk/ena/browser/view/{acc}",
                         content="BioSample record (metadata); sequences are in the runs / studies linked to it, not copied", standard="INSDC BioSample (MIxS-style attributes)")
            if r["study_accession"].strip():
                add_external(b, src, sample_id=smp, archive="ENA", accession_type="study", accession=r["study_accession"].strip(),
                             url=f"https://www.ebi.ac.uk/ena/browser/view/{r['study_accession'].strip()}", content="study (project) the sample belongs to")
            plain_depth = True
            if study in swapped:
                # (source-complete review, 2026-10-27) PRJEB4022: the sample depth is in the 'elevation' field (0.1-0.6, aliases 'Ex2H30', 'Mi7H51'); 'depth' = site altitude
                ev_ = r["elevation"].strip()
                if PLAIN.match(ev_) and add_depth(b, src, sample_id=smp, value=float(ev_), occ=occ, unit="m", basis="derived",
                                                   derivation=f"the record's 'elevation' field ({ev_}) holds the sample depth and its 'depth' field ({r['depth'].strip()}) "
                                                              "the site altitude (the same in every record of the study): swapped",
                                                   note="depth and elevation fields swapped by the submitter (SC 2026-10-27)"):
                    C.counts["depth_positions"] += 1
                    C.counts["depth_from_the_elevation_field_swapped_study"] += 1
                b.qc("sample", smp, "depth_elevation_swapped", f"'depth' {r['depth'].strip()!r} is the site altitude and 'elevation' {ev_!r} the sample depth (swapped in "
                     f"every record of {study}): depth loaded from the elevation field (SC 2026-10-27)")
                plain_depth = False
            elif ena_depth_is_elevation(r):
                # (source-complete review, 2026-10-27) Tree of Life METSED: the depth field repeats the elevation; the sample depth is unknown
                C.counts["depth_field_holds_the_elevation_not_loaded"] += 1
                b.qc("sample", smp, "depth_is_elevation", f"'depth' {r['depth'].strip()!r} repeats the record's elevation {r['elevation'].strip()!r}: it is not a sample depth; "
                     "no position loaded (SC 2026-10-27)")
                plain_depth = False
            else:
                dn_ = depth_numbers(r["depth"])
                plain_depth = not (dn_ and (dn_[2] or any(x < 0 for x in dn_[0]) or (dn_[1] is None and (study_unit.get(study) or ena_depth_unit_evidence(r, dn_[0])))))
                bio_depth(b, src, C, smp, occ, r["depth"], rec=r, study_unit=study_unit.get(study), study_big=study in study_big)
            if plain_depth and not lon_fix:
                # the spot check re-reads coordinates and depth as given: only records loaded without a reinterpretation
                rn.consider_spot("biosamples.ena", (smp, acc, lat_s, lon_s, r["depth"].strip(), title or alias or acc))
            C.counts["samples"] += 1
        rn.load("biosamples.ena", f"ena_{c0 // CHUNK_ROWS:03d}", b)
    rn.index_features(new_feats, owner_order=ORDER_CONST[ENA_SRC])
    if unlocated:
        OUT.mkdir(parents=True, exist_ok=True)
        with open(OUT / "repos_biosamples_unlocated.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["accession", "study", "title", "country", "reason"])
            w.writeheader()
            w.writerows(unlocated)
    C.extra["unlocated_csv"] = "hpc/out/repos_biosamples_unlocated.csv" if unlocated else None
    q = lambda s_, *a_: rn.con.execute(s_, a_).fetchone()[0]
    skipped = sum(s_["count"] for s_ in C.skipped if s_["what"] == "record")
    in_db_s = q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", src)
    in_db_b = q("SELECT COUNT(*) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", src)
    C.extra["reconciliation"] = {"records": {"source_rows": len(rows), "in_database": in_db_s + in_db_b, "skipped": skipped,
                                             "balanced": len(rows) == in_db_s + in_db_b + skipped,
                                             "detail": f"{in_db_s} samples + {in_db_b} genome-bin occurrences + {skipped} not loaded"}}
    C.extra["sample_level"] = {"sample_records_loaded_as_samples": C.counts["samples"], "genome_bin_records_not_samples": C.counts["genome_bin_records_attached_to_sampling_feature"],
                               "records_not_loadable": skipped, "of_which_without_coordinates": sum(1 for u in unlocated if u["reason"] == "no coordinates")}
    C.notes += ["a genome-bin BioSample ('..._bin_N', 'MAG ...') is a computed product of a metagenome, not a physical sample: it is an occurrence and an "
                "external record of the sampling feature of its location, so the sample count is not inflated",
                "material type MAT_BIO_SUB for every sample: the records describe the material sampled for sequencing; environment_material, "
                "isolation_source and the other MIxS text fields stay verbatim in occurrence.extra_as_given (material_as_given holds the first of "
                "environment_material, isolation_source, scientific_name)",
                "depth: the MIxS field is in metres; a text without a unit is loaded in metres with basis 'inferred' and counted; unitless values above "
                "10 m are flagged (probably cm)",
                "no coordinates: the schema needs a site point and no point is invented (country centroids would be inventions): "
                "hpc/out/repos_biosamples_unlocated.csv lists them",
                "(SC 2026-10-27) record-level scope screen (ena_scope): water / ice / snow of water bodies, lake / pond / lagoon sediment, sea and seep water, "
                "plants, 'Non-permafrost', isolates / cultures / single-organism samples, false substring hits of the search and laboratory incubations, "
                "microcosms and post-experiment subsamples (PI E) are loaded and tagged [scope:out:...] in sample.note; cryopeg brine and the initial "
                "(pre-incubation) state of an experiment stay; genome bins are read from the title, alias and description",
                "(SC 2026-10-27) longitude sign checked against the record's country (or the country of other studies at the same place); depth: decimal "
                "commas read, a negative depth whose record states the depth is read below the surface, the unit the records of a study write in their "
                "title / alias / description is used for their unitless depths, a study whose depth and elevation fields are swapped (PRJEB4022) is read "
                "the other way round, a depth that repeats the elevation is not loaded"]
    C.need("decision", {"what": "ENA records without coordinates", "count": sum(1 for u in unlocated if u["reason"] == "no coordinates"),
                        "detail": "5,092 records carry only a country / locality text; the schema cannot hold a sample without a site point. Options: leave them out "
                                  "(now), place them at a locality point taken from a gazetteer with a place_name_only radius, or fetch the study metadata"})


def mgrast(rn):
    C = rn.ctx("biosamples.mgrast")
    raw_dir = find_raw("mgrast")
    files = sorted(raw_dir.glob("search_*.json"))
    recs, terms = [], {}
    for f in files:
        j = json.loads(f.read_text(encoding="utf-8"), parse_float=str, parse_int=str)
        terms[f.name] = {"term": j.get("term"), "total_count": j.get("total_count"), "records": len(j.get("data", []))}
        for r in j.get("data", []):
            r = {k: ("" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in r.items()}   # bool / list / null as text
            r["_term"] = j.get("term")
            recs.append(r)
    C.read["search_hits"] = len(recs)
    C.extra["search_files"] = terms
    by_mg, by_sample = {}, defaultdict(list)
    retrieved = min((json.loads(f.read_text(encoding="utf-8")).get("retrieved_utc") or "")[:10] for f in files)
    for r in recs:
        mg = r.get("metagenome_id")
        if mg in by_mg:
            by_mg[mg]["_terms"].append(r["_term"])
            continue
        r["_terms"] = [r["_term"]]
        by_mg[mg] = r
    C.counts["duplicate_hits_across_search_terms"] = len(recs) - len(by_mg)
    for mg, r in by_mg.items():
        by_sample[r.get("sample_id") or f"(no sample id) {mg}"].append(r)
    C.read["metagenomes"] = len(by_mg)
    C.read["samples"] = len(by_sample)
    src, created = add_source(
        rn, "biosamples.mgrast", MGRAST_SRC, None,
        "MG-RAST metagenomics analysis server (Argonne National Laboratory / University of Chicago): public metagenomes found by the MG-RAST API search for "
        + ", ".join(f"'{t['term']}'" for t in terms.values()) + f"; retrieved {retrieved}. https://www.mg-rast.org", 2026,
        None, "no licence field in the search results (all hits are public); the MG-RAST terms of use apply (UNVERIFIED)", files[0],
        f"{len(by_mg)} public metagenomes in {len(by_sample)} samples (sample ids mgs...). Loaded as samples (material MAT_BIO_SUB) with the metagenome ids as external records.",
        handle="https://www.mg-rast.org/", source_type="database", retrieved_on=retrieved or None, is_compilation=1)
    if not src:
        C.notes.append("source bundle rejected: MG-RAST not loaded")
        return
    C.source_ids.append(src)
    C.extra["source_id"] = src
    b = Bundle("mgrast_samples", "MG-RAST permafrost searches: samples and metagenomes", "biosample_table",
               ["built by hpc/repos_adapter.py", "values verbatim: the JSON was read with numbers kept as text"])
    sites_seen = set()
    new_feats = []
    for n_s, (sample_id_text, mgs) in enumerate(lim(sorted(by_sample.items())), start=1):
        r0 = mgs[0]
        lat_s, lon_s = (r0.get("latitude") or "").strip(), (r0.get("longitude") or "").strip()
        loc = location_from_coords(lat_s, lon_s) if lat_s and lon_s else None
        locator = f"search result sample_id={sample_id_text}"
        if loc is None:
            C.skip("sample", 1, "no usable decimal-degree coordinates")
            C.counts["metagenomes_of_skipped_samples"] += len(mgs)
            continue
        lat, lon, unc, acc_cls, basis, crs = loc
        if lat < 0:
            C.skip("sample", 1, "Southern Hemisphere (the database covers the Northern Hemisphere permafrost region)")
            C.counts["metagenomes_of_skipped_samples"] += len(mgs)
            continue
        sid, fid = ids.stable("site", "mgrast", lat_s, lon_s), ids.stable("sf", "mgrast", lat_s, lon_s)
        if sid not in sites_seen:
            sites_seen.add(sid)
            place = (r0.get("location") or "").strip()
            elev = (r0.get("elevation") or "").strip()
            add_site_sf(b, site_id=sid, sf_id=fid, name=f"{place or r0.get('country') or 'MG-RAST samples'} ({lat_s} {lon_s})", lat=lat, lon=lon, acc=acc_cls, unc=unc,
                        basis=basis, coords=f"{lat_s} {lon_s}", crs=f"{crs} (MG-RAST 'latitude' and 'longitude'; datum not stated)", sf_type="grab_locality",
                        label=f"{lat_s} {lon_s}", region=place or None, surface_elevation_m=(float(elev) if PLAIN.match(elev) else None),
                        elevation_datum=("as given in the 'elevation' field (MIxS: metres)" if PLAIN.match(elev) else None),
                        note="locality of one or more MG-RAST samples with the same coordinates")
            new_feats.append({"sf_id": fid, "label_as_given": f"{lat_s} {lon_s}", "sf_type_code": "grab_locality", "lat": lat, "lon": lon, "location_uncertainty_m": unc})
        smp = ids.stable("smp", "mgrast", sample_id_text)
        cdate = collection_date(r0.get("collection_date"))
        mat = (r0.get("material") or "").strip() or None
        b.add("sample", {"sample_id": smp, "label": (r0.get("sample_name") or r0.get("name") or sample_id_text), "sf_id": fid, "sample_kind": "field_sample",
                         "material_type_code": "MAT_BIO_SUB", "material_as_given": mat, "physical_status": "unknown", "existence_evidence": "listed_in_dataset",
                         "collection_date": cdate,
                         "note": "MG-RAST sample (MIxS-style environmental metadata); material type MAT_BIO_SUB because the record describes the material sampled for sequencing"})
        sample_keys = ("sample_id", "sample_name", "latitude", "longitude", "elevation", "depth", "collection_date", "location", "country", "continent", "biome", "biome_id",
                       "feature", "feature_id", "material", "material_id", "env_package", "env_package_type", "env_package_name", "env_package_id", "project_id", "project_name",
                       "project_funding", "PI_firstname", "PI_lastname", "PI_organization", "PI_organization_country", "temperature", "altitude")
        extra = {"sample": {k: r0[k] for k in sample_keys if (r0.get(k) or "").strip()},
                 "metagenomes": [{k: v for k, v in m.items() if k not in sample_keys and not k.startswith("_") and (v or "").strip()} | {"found_by_search_terms": m["_terms"]} for m in mgs]}
        diff = [k for k in ("latitude", "longitude", "depth", "collection_date") if len({(m.get(k) or "") for m in mgs}) > 1]
        occ = add_occurrence(b, src, "sample", smp, locator, label=r0.get("sample_name") or sample_id_text, lat=lat_s, lon=lon_s, elev=(r0.get("elevation") or None),
                             date=r0.get("collection_date"), extra=extra,
                             note=f"metagenomes of this sample disagree on {diff}" if diff else None)
        add_alt_id(b, "sample", smp, "mgrast_sample", sample_id_text, "MG-RAST")
        if (r0.get("project_id") or "").strip():
            add_alt_id(b, "sample", smp, "mgrast_project", r0["project_id"].strip(), "MG-RAST")
        for m in mgs:
            mg = m["metagenome_id"]
            add_external(b, src, sample_id=smp, archive="MG-RAST", accession_type="metagenome", accession=mg,
                         url=f"https://www.mg-rast.org/mgmain.html?mgpage=overview&metagenome={mg}",
                         content="; ".join(f"{k}={m[k]}" for k in ("sequence_type", "seq_meth", "target_gene", "sequence_count_raw", "library_id") if (m.get(k) or "").strip()),
                         standard="MIxS (as exposed by MG-RAST)")
            C.counts["metagenome_external_records"] += 1
        if diff:
            C.counts["samples_whose_metagenomes_disagree_on_a_sample_field"] += 1
        bio_depth(b, src, C, smp, occ, r0.get("depth") or "")
        rn.consider_spot("biosamples.mgrast", (smp, sample_id_text, lat_s, lon_s, (r0.get("depth") or "").strip(), r0.get("sample_name") or r0.get("name") or sample_id_text))
        for k in ("temperature", "altitude"):
            if (r0.get(k) or "").strip():
                C.kept_verbatim[k] += 1
        C.counts["samples"] += 1
    ok = rn.load("biosamples.mgrast", "mgrast_samples", b)
    if ok:
        rn.index_features(new_feats, owner_order=ORDER_CONST[MGRAST_SRC])
    q = lambda s_, *a_: rn.con.execute(s_, a_).fetchone()[0]
    skipped = sum(s_["count"] for s_ in C.skipped if s_["what"] == "sample")
    in_db = q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sample' AND source_id=?", src)
    mg_db = q("SELECT COUNT(*) FROM external_record WHERE source_id=? AND archive='MG-RAST'", src)
    C.extra["reconciliation"] = {
        "samples": {"source_rows": len(by_sample), "in_database": in_db, "skipped": skipped, "balanced": len(by_sample) == in_db + skipped},
        "metagenomes": {"source_rows": len(by_mg), "in_database": mg_db, "skipped": C.counts["metagenomes_of_skipped_samples"],
                        "balanced": len(by_mg) == mg_db + C.counts["metagenomes_of_skipped_samples"]}}
    C.extra["sample_level"] = {"sample_records_loaded_as_samples": C.counts["samples"], "metagenomes_as_external_records": C.counts["metagenome_external_records"]}
    C.notes += ["a sample can carry several metagenomes (libraries): one external record per metagenome id; the sample is loaded once",
                "temperature and altitude (13 and 6 records) have no unit written: kept verbatim in occurrence.extra_as_given, not loaded as measurements"]


def gbif(rn):
    C = rn.ctx("biosamples.gbif")
    base = find_raw("gbif")
    seen = {}
    files = {}
    for f in sorted(base.glob("datasets_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        files[f.name] = {"query": j.get("q"), "count": j.get("count"), "datasets": len(j.get("results", []))}
        for r in j.get("results", []):
            seen.setdefault(r["key"], {"key": r["key"], "title": r.get("title"), "doi": r.get("doi"), "type": r.get("type"), "recordCount": r.get("recordCount"),
                                       "license": r.get("license"), "publishingCountry": r.get("publishingCountry"), "queries": []})["queries"].append(j.get("q"))
    detail = sorted((base / "datasets").glob("*.json")) if (base / "datasets").is_dir() else []
    C.read["catalogue_files"] = len(files)
    C.read["datasets"] = len(seen)
    C.read["dataset_detail_files"] = len(detail)
    C.extra["catalogue_files"] = files
    C.extra["by_type"] = dict(Counter(d["type"] for d in seen.values()))
    C.extra["record_count_sum"] = sum(int(d["recordCount"] or 0) for d in seen.values())
    C.extra["by_licence"] = dict(Counter(d["license"] for d in seen.values()))
    C.extra["datasets_with_doi"] = sum(1 for d in seen.values() if d["doi"])
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "repos_gbif_datasets.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["key", "title", "doi", "type", "recordCount", "license", "publishingCountry", "queries"])
        w.writeheader()
        for d in sorted(seen.values(), key=lambda x: -int(x["recordCount"] or 0)):
            w.writerow({**d, "queries": "; ".join(sorted(set(d["queries"])))})
    in_db = rn.con.execute("SELECT COUNT(*) FROM source WHERE lower(doi) IN (%s)" % ",".join("?" * len(seen)),
                           [d["doi"].lower() for d in seen.values() if d["doi"]]).fetchone()[0] if any(d["doi"] for d in seen.values()) else 0
    C.extra["datasets_already_in_database_by_doi"] = in_db
    C.extra["sample_level"] = {"sample_records": 0, "datasets_in_catalogue": len(seen), "level": "dataset catalogue only"}
    C.notes += ["the GBIF harvest holds dataset catalogue entries only (title, DOI, type, record count, licence): no occurrence or sampling-event records are on disk, "
                "so nothing is loaded; occurrence records of a dataset can be retrieved through the open GBIF occurrence search API (datasetKey), "
                "which needs a separate fetch job (list: hpc/out/repos_gbif_datasets.csv)"]
    C.need("data not on disk", {"what": "GBIF occurrence records", "datasets": len(seen), "record_count_sum": C.extra["record_count_sum"],
                                "detail": "fetch per datasetKey from the GBIF occurrence search API, then map Darwin Core (decimalLatitude, decimalLongitude, minimumDepthInMeters, "
                                          "maximumDepthInMeters, eventDate, materialSampleID, occurrenceID) to samples"})


def adc(rn):
    import repos_adc
    repos_adc.RAW = RAW
    repos_adc.run(rn, LIMIT, ADC_ONLY, skip=ADC_SKIP)


def biosamples(rn):
    for fn in (ena, mgrast, gbif):
        try:
            fn(rn)
        except FileNotFoundError as e:
            rn.ctx(f"biosamples.{fn.__name__}").extra["not_run"] = str(e)[:300]
            rn.ctx(f"biosamples.{fn.__name__}").need("input missing", str(e)[:300])


# =====================================================================================================================
# 3. NCDC (NIEER, China): metadata records
# =====================================================================================================================
TABULAR_EXT = (".csv", ".tsv", ".txt", ".dat", ".xlsx", ".xls", ".xlsm")


def ncdc(rn):
    C = rn.ctx("ncdc")
    base = find_raw("ncdc")
    recs = []
    for d in sorted(os.listdir(base)):
        p = base / d / "metadata.json"
        if p.is_file():
            recs.append(json.loads(p.read_text(encoding="utf-8")))
    files = [p for p in base.rglob("*") if p.is_file() and p.parent.name != "_metadata" and p.parent != base]
    data_files = [p for p in files if p.suffix.lower() in TABULAR_EXT or p.suffix.lower() in (".tif", ".tiff", ".nc", ".shp", ".zip", ".rar", ".dbf")]
    C.read["metadata_records"] = len(recs)
    C.read["files_on_disk_besides_metadata_json"] = len(data_files)
    C.read["list_pages_html"] = sum(1 for p in (base / "_metadata").glob("*.html")) if (base / "_metadata").is_dir() else 0
    cand = {}
    cp = PSDB / "harvest_databases" / "ncdc_candidates.csv"
    if cp.exists():
        cand = {r["uuid"]: r for r in csv.DictReader(open(cp, encoding="utf-8", newline=""))}
    rows = []
    for r in recs:
        c = cand.get(r["id"], {})
        en = (r.get("i18n") or {}).get("en") or {}
        rows.append({"uuid": r["id"], "title_en": r.get("title_en") or en.get("title", ""), "title_cn": r.get("title_cn", ""), "category": r.get("category", ""),
                     "share_type": r.get("ds_share_type", ""), "format": r.get("ds_format", ""), "files": r.get("ds_files_count"), "bytes": r.get("ds_total_size"),
                     "doi": r.get("doi_value", ""), "cstr": r.get("cstr", ""), "licence": r.get("license_type", ""), "harvest_decision": c.get("decision", ""),
                     "harvest_data_kind": c.get("data_kind", ""), "bbox": f"{r.get('ds_acq_lon_west')},{r.get('ds_acq_lat_south')},{r.get('ds_acq_lon_east')},{r.get('ds_acq_lat_north')}",
                     "begin": r.get("ds_acq_start_time", ""), "end": r.get("ds_acq_end_time", ""), "data_on_disk": 0,
                     "downloadable_without_login": int(r.get("ds_share_type") == "open-access")})
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "repos_ncdc_inventory.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["uuid"])
        w.writeheader()
        w.writerows(rows)
    inc = [r for r in rows if r["harvest_decision"].startswith("include")]
    C.extra["share_type_all"] = dict(Counter(r["share_type"] for r in rows))
    C.extra["sample_level_candidates"] = {"include": sum(1 for r in rows if r["harvest_decision"] == "include"),
                                          "include_undescribed": sum(1 for r in rows if r["harvest_decision"] == "include_undescribed"),
                                          "by_share_type": dict(Counter(r["share_type"] for r in inc)),
                                          "open_access": sum(1 for r in inc if r["share_type"] == "open-access"),
                                          "with_doi_or_cstr": sum(1 for r in inc if r["doi"] or r["cstr"])}
    C.extra["decision_all"] = dict(Counter(r["harvest_decision"] for r in rows))
    C.extra["tables_with_headers_found"] = 0
    C.extra["sample_level"] = {"sample_records": 0, "sample_level_candidates_by_harvest_decision": C.extra["sample_level_candidates"]["include"] + C.extra["sample_level_candidates"]["include_undescribed"],
                               "data_tables_on_disk": len([p for p in data_files if p.suffix.lower() in TABULAR_EXT]), "level": "metadata records only"}
    C.extra["inventory_csv"] = "hpc/out/repos_ncdc_inventory.csv"
    C.notes += [
        f"the NCDC harvest holds {len(recs)} metadata JSON records (one per dataset) and {C.read['list_pages_html']} portal list pages, and NO data file: "
        "there is no table, no header and no Chinese column name on disk to map",
        "datasets are 'apply-access' (application to the centre), 'login-access' (account) or 'open-access'; only open-access datasets could be fetched by a job "
        "without credentials, and even those need the portal's download page (no direct file URL is in the metadata)",
        "loaded: nothing. The generic table engine (hpc/repos_adc.py) and the rules of hpc/repos_colmap.py read Chinese headers (经度 纬度 深度 含水量 有机碳 ...): "
        "when data files are placed under raw/ncdc/<uuid>/ this sub-adapter loads them with the same mapping approach"]
    C.need("data not on disk", {"what": "NCDC data tables", "sample_level_candidates": C.extra["sample_level_candidates"]["include"] + C.extra["sample_level_candidates"]["include_undescribed"],
                                "open_access_candidates": C.extra["sample_level_candidates"]["open_access"],
                                "detail": "list in hpc/out/repos_ncdc_inventory.csv (harvest_decision include / include_undescribed); a person has to apply for or download the "
                                          "data through the portal"})
    tab_files = [p for p in data_files if p.suffix.lower() in TABULAR_EXT]
    if tab_files:                                   # data tables are on disk: the generic table engine (hpc/repos_adc.py) maps and loads them
        import repos_adc
        repos_adc.RAW = RAW
        C.notes.append(f"{len(tab_files)} data tables found next to the metadata: loaded with the table engine (Chinese headers by the word lists of hpc/repos_colmap.py)")
        repos_adc.run(rn, LIMIT, "", repo="ncdc")
    other = [p for p in data_files if p.suffix.lower() not in TABULAR_EXT]
    if other:
        C.notes.append(f"{len(other)} files that are not tables (tif, shp, nc, zip ...) are on disk: not loaded")
        C.need("files on disk not loaded", {"count": len(other), "examples": [rel_path(p) for p in other[:5]]})


# =====================================================================================================================
# 4. NSIDC catalogue (OpenSearch XML): metadata only
# =====================================================================================================================
def nsidc(rn):
    import xml.etree.ElementTree as ET
    C = rn.ctx("nsidc")
    base = find_raw("nsidc")
    ns = {"a": "http://www.w3.org/2005/Atom", "n": "https://nsidc.org/ns/opensearch/1.1/", "g": "http://www.georss.org/georss"}
    seen = {}
    xmls = sorted((base / "_metadata").glob("q*_p*.xml"))
    for p in xmls:
        for e in ET.parse(p).getroot().findall("a:entry", ns):
            i = e.findtext("a:id", "", ns)
            seen.setdefault(i, {"id": i, "version": e.findtext("n:datasetVersion", "", ns), "title": e.findtext("a:title", "", ns), "program": e.findtext("n:supportingProgram", "", ns),
                                "box": e.findtext("g:box", "", ns), "dates": "", "download": "", "docs": ""})
            for l in e.findall("a:link", ns):
                if l.get("rel") == "download-data":
                    seen[i]["download"] = l.get("href")
                elif (l.get("title") or "") == "Documentation" or l.get("rel") == "describedBy" and "nsidc.org/data/" in (l.get("href") or ""):
                    seen[i]["docs"] = seen[i]["docs"] or l.get("href")
    cand = {}
    cp = PSDB / "harvest_databases" / "nsidc_candidates.csv"
    if cp.exists():
        cand = {r["dataset_id"]: r for r in csv.DictReader(open(cp, encoding="utf-8", newline=""))}
    files = [p for p in base.rglob("*") if p.is_file() and p.parent.name != "_metadata"]
    loaded = {r[0]: r[1] for r in rn.con.execute("SELECT upper(replace(source_id, 'src:nsidc:', '')), source_id FROM source WHERE source_id LIKE 'src:nsidc:%'")}
    rows = []
    for i, v in sorted(seen.items()):
        c = cand.get(i, {})
        rows.append({"dataset_id": i, "version": v["version"], "title": v["title"], "program": v["program"], "bbox_s_w_n_e": v["box"], "harvest_decision": c.get("decision", ""),
                     "data_on_disk": 0, "already_in_database_as": loaded.get(i.upper(), ""), "download_page": v["download"], "documentation": v["docs"]})
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "repos_nsidc_inventory.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["dataset_id"])
        w.writeheader()
        w.writerows(rows)
    inc = [r for r in rows if r["harvest_decision"].startswith("include")]
    C.read["catalogue_xml_files"] = len(xmls)
    C.read["datasets_in_catalogue"] = len(rows)
    C.read["data_files_on_disk"] = len(files)
    C.extra["harvest_decision"] = dict(Counter(r["harvest_decision"] for r in rows))
    C.extra["sample_level_candidates_include"] = len([r for r in rows if r["harvest_decision"] == "include"])
    C.extra["already_in_database"] = {r["dataset_id"]: r["already_in_database_as"] for r in rows if r["already_in_database_as"]}
    C.extra["inventory_csv"] = "hpc/out/repos_nsidc_inventory.csv"
    C.extra["sample_level"] = {"sample_records": 0, "sample_level_candidates_by_harvest_decision": len(inc), "data_files_on_disk": len(files), "level": "catalogue metadata only"}
    C.notes += [f"the NSIDC harvest holds {len(xmls)} OpenSearch result files (catalogue metadata of {len(rows)} datasets) and NO data file",
                "GGD601 (Land Resources of Russia, IIASA/RAS soil profiles) is already loaded by hpc/soils_adapter.py as src:nsidc:ggd601: it is not loaded a second time",
                "GGD402 (Yamal boreholes, Minkin & Melnikov) and the other Russian / Canadian CAPS-era sets are listed with their download pages; their data have to be "
                "fetched (the order forms are 'direct download, with optional registration page') before a deterministic mapping can be written and tested"]
    C.need("data not on disk", {"what": "NSIDC data files", "include_candidates": len(inc), "detail": "list in hpc/out/repos_nsidc_inventory.csv (harvest_decision include); "
                                "approve a fetch job first: nothing was downloaded by this adapter"})
    tab_dirs = [d for d in (base.iterdir() if base.is_dir() else []) if d.is_dir() and d.name != "_metadata" and any(f.suffix.lower() in TABULAR_EXT for f in d.iterdir() if f.is_file())]
    if tab_dirs:                                    # data tables of a dataset are on disk: the generic table engine maps and loads them
        import repos_adc
        repos_adc.RAW = RAW
        C.notes.append(f"data tables found for {len(tab_dirs)} datasets: loaded with the table engine")
        repos_adc.run(rn, LIMIT, "", repo="nsidc")


# =====================================================================================================================
# 5. DataCite candidate metadata: a report, nothing is loaded
# =====================================================================================================================
OPEN_RIGHTS = re.compile(r"^(cc0|cc-by|cc by|ccby|cc-zero|odc|pddl|public domain|open access|openaccess|mit|apache|gpl|bsd|eupl|etalab|ogl)", re.I)
CLOSED_RIGHTS = re.compile(r"closed|embargo|restricted|private|on request|upon request|apply|login|collaborat|permission", re.I)


def datacite(rn):
    C = rn.ctx("datacite")
    base = find_raw("datacite") / "_metadata"
    cand = {}
    cp = PSDB / "harvest_databases" / "datacite_candidates.csv"
    if cp.exists():
        cand = {r["doi"].lower(): r for r in csv.DictReader(open(cp, encoding="utf-8", newline=""))}
    known = {r[0] for r in rn.con.execute("SELECT lower(doi) FROM source WHERE doi IS NOT NULL")}
    adc_dirs = {d.lower() for d in os.listdir(RAW / "arcticdata")} if (RAW / "arcticdata").is_dir() else set()
    pan = {d for d in os.listdir(RAW / "pangaea")} if (RAW / "pangaea").is_dir() else set()
    seen = {}
    n_records = 0
    for f in sorted(base.glob("q*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        for pg in j.get("pages", []):
            for r in (pg.get("data", []) if isinstance(pg, dict) else pg):
                n_records += 1
                at = r.get("attributes", {})
                doi = (at.get("doi") or r.get("id") or "").lower()
                if not doi or doi in seen:
                    continue
                rights = at.get("rightsList") or []
                rid = next((x.get("rightsIdentifier") or x.get("rights") or "" for x in rights), "")
                access = "open_licence" if OPEN_RIGHTS.match(rid or "") else ("closed_or_conditional" if CLOSED_RIGHTS.search(rid or "") else ("unknown" if not rid else "other_licence"))
                client = ((r.get("relationships") or {}).get("client") or {}).get("data", {}).get("id", "")
                pk = re.sub(r"[^A-Za-z0-9._-]", "_", "doi:" + doi)
                in_db = doi in known or ("doi_" + doi.replace("/", "_")) in adc_dirs or (doi.startswith("10.1594/pangaea.") and doi.rsplit(".", 1)[-1] in pan)
                seen[doi] = {"doi": doi, "client": client, "repository": cand.get(doi, {}).get("repository", ""), "title": ((at.get("titles") or [{}])[0].get("title") or "")[:200],
                             "year": at.get("publicationYear"), "rights": rid, "access": access, "formats": "; ".join(at.get("formats") or [])[:80],
                             "sizes": "; ".join(at.get("sizes") or [])[:60], "url": at.get("url") or "", "content_url": ("; ".join(at.get("contentUrl") or []) if isinstance(at.get("contentUrl"), list) else (at.get("contentUrl") or ""))[:200],
                             "harvest_decision": cand.get(doi, {}).get("decision", ""), "already_in_database": int(in_db)}
    rows = sorted(seen.values(), key=lambda x: (x["client"], x["doi"]))
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "repos_datacite_downloadable.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["doi"])
        w.writeheader()
        w.writerows(rows)
    inc = [r for r in rows if r["harvest_decision"] in ("include", "include_undescribed")]
    by_client = defaultdict(Counter)
    for r in inc:
        by_client[r["repository"] or r["client"]][r["access"]] += 1
    C.read["records_in_files"] = n_records
    C.read["unique_dois"] = len(rows)
    C.extra["harvest_decision"] = dict(Counter(r["harvest_decision"] for r in rows))
    C.extra["include_candidates"] = len(inc)
    C.extra["include_candidates_open_licence"] = sum(1 for r in inc if r["access"] == "open_licence")
    C.extra["include_candidates_already_in_database"] = sum(1 for r in inc if r["already_in_database"])
    C.extra["include_candidates_open_licence_not_in_database"] = sum(1 for r in inc if r["access"] == "open_licence" and not r["already_in_database"])
    C.extra["include_by_repository_and_access"] = {k: dict(v) for k, v in sorted(by_client.items(), key=lambda kv: -sum(kv[1].values()))[:25]}
    C.extra["access_all"] = dict(Counter(r["access"] for r in rows))
    C.extra["report_csv"] = "hpc/out/repos_datacite_downloadable.csv"
    C.extra["sample_level"] = {"sample_records": 0, "sample_level_candidates_by_harvest_decision": len(inc), "level": "dataset metadata only (nothing loaded by design)"}
    C.notes += ["nothing is loaded from DataCite: the records describe datasets that live in other repositories (Zenodo, Figshare, Dryad, Mendeley Data, EDI, Neotoma ...)",
                "'open_licence' = a Creative Commons / public-domain / open-access rights statement in the DataCite record; it says nothing about whether a file can be "
                "downloaded without login (that needs the repository's API: see the connectors of hpc/discover_connectors.py)"]


def verify_biosamples(rn):
    """Re-read 20 loaded ENA samples and 20 MG-RAST samples from the harvested files (own parse) and compare coordinates, label and depth."""
    res = {"checked": 0, "passed": 0, "failed": [], "examples": []}
    csv.field_size_limit(10 ** 9)
    ena_rows = None
    mg = None
    for comp in ("biosamples.ena", "biosamples.mgrast"):
        for rec in rn.spot.get(comp, []):
            smp, acc, lat_s, lon_s, depth_s, label = rec
            row = rn.con.execute("SELECT s.label, st.lat, st.lon FROM sample s JOIN sampling_feature f ON f.sf_id=s.sf_id JOIN site st ON st.site_id=f.site_id WHERE s.sample_id=?", (smp,)).fetchone()
            pos = rn.con.execute("SELECT value, top, bottom, unit FROM position WHERE sample_id=? AND axis='depth_below_surface'", (smp,)).fetchall()
            res["checked"] += 1
            try:
                if comp == "biosamples.ena":
                    if ena_rows is None:
                        ena_rows = {r["sample_accession"].strip(): r for r in csv.DictReader(open(find_raw("ena/samples_permafrost.tsv"), encoding="utf-8", newline=""), delimiter="	")}
                    src_row = ena_rows[acc]
                    f_lat, f_lon, f_depth = src_row["lat"].strip(), src_row["lon"].strip(), src_row["depth"].strip()
                else:
                    if mg is None:
                        mg = {}
                        for f in sorted(find_raw("mgrast").glob("search_*.json")):
                            for r in json.loads(f.read_text(encoding="utf-8"), parse_float=str, parse_int=str).get("data", []):
                                mg.setdefault(r.get("sample_id"), {k: ("" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in r.items()})
                    src_row = mg[acc]
                    f_lat, f_lon, f_depth = (src_row.get("latitude") or "").strip(), (src_row.get("longitude") or "").strip(), (src_row.get("depth") or "").strip()
                pd = parse_depth_text(f_depth)
                if pd:
                    exp = (pd[2], pd[0], pd[1])                       # value, top, bottom
                    got = (pos[0][0], pos[0][1], pos[0][2]) if pos else (None, None, None)
                    depth_ok = len(pos) == 1 and all((e is None and g is None) or (e is not None and g is not None and abs(e - g) < 1e-9) for e, g in zip(exp, got))
                else:
                    depth_ok = not pos
                ok = row is not None and abs(row[1] - float(f_lat)) < 1e-9 and abs(row[2] - float(f_lon)) < 1e-9 and depth_ok
                ex = {"source": comp, "key": acc, "file_lat_lon": [f_lat, f_lon], "database_lat_lon": [row[1], row[2]] if row else None, "file_depth": f_depth,
                      "database_depth": [list(x) for x in pos]}
            except Exception as e_:
                ok, ex = False, {"source": comp, "key": acc, "problem": f"{type(e_).__name__}: {e_}"[:200]}
            res["passed"] += bool(ok)
            if not ok:
                res["failed"].append(ex)
            res["examples"].append(ex)
    return res


def verify_adc(rn):
    import repos_adc
    return repos_adc.verify_adc(rn, "adc")


def verify_ncdc(rn):
    import repos_adc
    return repos_adc.verify_adc(rn, "ncdc")


def external(repo):
    """(2026-11-07) a repository whose datasets a person downloaded through its web page (raw/<repo>/<doi_...>/ with metadata.json):
    loaded by the table engine like an ADC package; nothing to do when the folder is absent"""
    def fn(rn):
        import repos_adc
        try:
            base = find_raw(repo)
        except FileNotFoundError:                       # no dataset downloaded from this repository yet: nothing to load, not a problem
            rn.ctx(repo).notes.append("no dataset of this repository on disk")
            return
        repos_adc.RAW = base.parent
        rn.ctx(repo).notes.append(f"datasets downloaded by a person through the repository's page: {sorted(d.name for d in base.iterdir() if d.is_dir())}")
        repos_adc.run(rn, LIMIT, "", repo=repo)
    return fn


def verify_ornldaac(rn):
    import repos_adc
    return repos_adc.verify_adc(rn, "ornldaac")


def verify_sciencebase(rn):
    import repos_adc
    return repos_adc.verify_adc(rn, "sciencebase")


def verify_nsidc(rn):
    import repos_adc
    return repos_adc.verify_adc(rn, "nsidc")


EXTRA_VERIFIERS = {"biosamples": verify_biosamples, "adc": verify_adc, "ncdc": verify_ncdc, "nsidc": verify_nsidc,
                   "ornldaac": verify_ornldaac, "sciencebase": verify_sciencebase}
SOURCES = {"adc": ("adc", adc), "ncscd": ("ncscd", ncscd), "biosamples": ("biosamples", biosamples), "ncdc": ("ncdc", ncdc), "nsidc": ("nsidc", nsidc),
           "datacite": ("datacite", datacite), "ornldaac": ("ornldaac", external("ornldaac")), "sciencebase": ("sciencebase", external("sciencebase"))}
SRC_ID = {"ncscd": NCSCD_SRC}
USED_CODES = {"licence": ("CC-BY-3.0", "CC0-1.0", "CC-BY-4.0"), "sampling_feature_type": ("pit", "core", "grab_locality", "borehole", "exposure"),
              "material_type": ("MAT_BIO_SUB", "MAT_SED", "MAT_ORG", "MAT_CORE", "MAT_ICE", "MAT_WATER_PORE", "MAT_WATER_MELT", "MAT_WATER_REF"),
              "location_accuracy": ("rounded_coordinates", "precise_method_unstated", "place_name_only"),
              # ice form / genesis / timing of the pure-ice layers of the Jorgenson / Kanevskiy stratigraphy tables (repos_adc.MASSIVE_ICE; audit R3-05a)
              "ice_form": ("FORM_WEDGE", "FORM_MASSIVE", "FORM_MASSIVE_IRREG", "FORM_LENS"),
              "ice_genesis": ("GEN_WEDGE", "GEN_TKCAVE", "GEN_BUR_GLAC", "GEN_INTR", "GEN_PINGO", "GEN_SEG"),
              "ice_timing": ("TIM_EPI", "TIM_SYN")}


def reconcile_ncscd(rn, C, sid):
    q = lambda s, *p: rn.con.execute(s, p).fetchone()[0]
    skipped = sum(s["count"] for s in C.skipped if s["what"] == "pedon row")
    return {"pedon_rows": {"source_rows": C.read["pedon_rows"], "in_database": q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid),
                           "skipped": skipped, "balanced": C.read["pedon_rows"] == q("SELECT COUNT(DISTINCT entity_id) FROM occurrence WHERE entity_kind='sampling_feature' AND source_id=?", sid) + skipped}}


def main():
    global LIMIT, MATCH, BUNDLES, ADC_ONLY, ADC_SKIP
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of: " + ",".join(SOURCES))
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--summary", default=str(OUT / "summary_repos.json"))
    ap.add_argument("--bundles", default=str(BUNDLES), help="where the loaded bundles are written (scratch)")
    ap.add_argument("--limit", type=int, default=0, help="first N rows / packages of each repository (smoke tests only)")
    ap.add_argument("--no-match", action="store_true", help="write no identity assertions")
    ap.add_argument("--adc-only", default="", help="comma list of ADC package folder name endings (smoke tests), e.g. A2H12V928,A22J6853K")
    ap.add_argument("--adc-skip", default="", help="comma list of ADC package folder name endings to leave out (tests that split the run into 30-minute jobs)")
    ap.add_argument("--raw-root", default="", help="read the repositories from this folder instead of harvest_databases/raw (tests with synthetic data)")
    ap.add_argument("--out-dir", default="", help="write the CSV reports here instead of hpc/out (tests)")
    a = ap.parse_args()
    if a.raw_root:
        globals()["RAW"] = Path(a.raw_root)
    if a.out_dir:
        globals()["OUT"] = Path(a.out_dir)
        Path(a.out_dir).mkdir(parents=True, exist_ok=True)
        import repos_adc
        repos_adc.OUT = Path(a.out_dir)
    LIMIT, MATCH, BUNDLES, ADC_ONLY, ADC_SKIP, db, t0 = a.limit, not a.no_match, Path(a.bundles), a.adc_only, a.adc_skip, Path(a.db), time.time()
    chosen = [c for c in (a.only.split(",") if a.only else SOURCES) if c]
    assert all(c in SOURCES for c in chosen), f"--only takes {list(SOURCES)}"
    for p in (BUNDLES, db.parent, Path(a.summary).parent):
        p.mkdir(parents=True, exist_ok=True)
    existed = db.exists()
    if existed:                                                 # append to the existing database, never recreate it
        con = sqlite3.connect(db, timeout=600)
        con.execute("PRAGMA foreign_keys = ON")
    else:
        con = loader.create_db(db)
    con.execute("PRAGMA busy_timeout = 600000")
    vocab = loader.vocab_of(con)
    refreshed = 0
    if any(c not in vocab.get(slot, set()) for slot, codes in USED_CODES.items() for c in codes):
        refreshed = loader.load_vocab(con)                      # INSERT OR REPLACE from nomenclature/vocab: only adds or updates terms
        con.commit()
        vocab = loader.vocab_of(con)
    missing = [(slot, c) for slot, codes in USED_CODES.items() for c in codes if c not in vocab.get(slot, set())]
    known = {t: set() for t in validator.PK}                    # filled lazily: Runner.load asks the database per bundle
    loader.known_ids, loader.vocab_of = (lambda c: known), (lambda c: vocab)
    rn = Runner(con, known, vocab, BUNDLES)
    rn.canon = {c: u for c, u in con.execute("SELECT code, canonical_unit FROM vocab_term WHERE slot='variable'")}
    t_m = time.time()
    rn.matcher = Matcher(con) if MATCH else None
    if rn.matcher:
        rn.matcher.set_order(order_of_source)
    print(f"matcher index: {len(rn.matcher.feat) if rn.matcher else 0} features, {time.time() - t_m:.0f} s", flush=True)
    failed, no_input = {}, {}
    for key in chosen:
        comp, fn = SOURCES[key]
        t1 = time.time()
        try:
            fn(rn)
        except FileNotFoundError as e:                          # the harvest did not deliver this repository
            no_input[comp] = str(e)[:400]
            print(comp, "NOT RUN, input missing:", no_input[comp], flush=True)
        except Exception as e:                                  # changed input or a bug: log and carry on with the next
            import traceback
            failed[comp] = f"{type(e).__name__}: {e}"[:700]
            print(traceback.format_exc()[-2500:], flush=True)
        print(comp, "done" if comp not in failed and comp not in no_input else ("FAILED " + failed[comp] if comp in failed else "not run"),
              f"{time.time() - t1:.0f} s", dict(rn.stats[comp]["loaded"]), flush=True)
    finalize_error = None
    for attempt in range(1, 6):
        try:
            loader.finalize(con)
            finalize_error = None
            break
        except sqlite3.OperationalError as e_:                      # database is locked: another process reads or writes it; wait and try again
            finalize_error = f"{type(e_).__name__}: {e_}"
            print(f"finalize attempt {attempt} failed: {finalize_error}", flush=True)
            time.sleep(60)
    q = lambda s, *p: con.execute(s, p).fetchone()[0]
    summary = {"run": {"database": str(db), "database_existed": existed, "vocab_terms_refreshed": refreshed, "limit": LIMIT, "only": chosen,
                       "schema_version": q("SELECT value FROM psdb_meta WHERE key='schema_version'"), "seconds": round(time.time() - t0),
                       "build_failed": failed, "not_run_input_missing": no_input, "vocab_codes_missing": missing,
                       "identity_matching": "on" if MATCH else "off (--no-match)"},
               "repositories": {}, "db_counts": {t: q(f"SELECT COUNT(*) FROM {t}") for t in
                                                 ("site", "sampling_feature", "interval", "sample", "aggregate", "measurement", "occurrence", "position",
                                                  "method", "source", "source_citation", "qc_issue", "identity_assertion", "alternate_identifier", "external_record")}}
    names = []
    for key in chosen:
        comp = SOURCES[key][0]
        names += [n for n in rn.ctxs if n == comp or n.startswith(comp + ".")] or [comp]
    for comp in names:
        key = comp.split(".")[0]
        st, C = rn.stats[comp], rn.ctxs.get(comp) or Ctx(comp)
        sid = C.extra.get("source_id")
        recon = None
        try:
            if comp == "ncscd" and sid:
                recon = reconcile_ncscd(rn, C, sid)
            elif C.extra.get("reconciliation") is not None:
                recon = C.extra["reconciliation"]
        except Exception as e:
            recon = {"error": f"{type(e).__name__}: {e}"[:300]}
        summary["repositories"][comp] = {
            "source_ids": C.source_ids, "build_failed": failed.get(comp), "not_run_input_missing": no_input.get(comp), "seen": dict(C.read),
            "sample_level": C.extra.get("sample_level"), "rows_read": dict(C.read),
            "loaded_this_run": dict(st["loaded"]), "already_in_db_dropped": dict(st["already_in_db"]),
            "bundles": {"loaded": st["bundles_loaded"], "unchanged": st["bundles_unchanged"], "rejected": st["bundles_rejected"]},
            "rejected": st["rejected"], "measurements_by_variable": dict(st["measurements_by_variable"]), "skipped": C.skipped,
            "columns_kept_verbatim_not_loaded_as_measurements": dict(C.kept_verbatim), "flags_on_loaded_rows": dict(C.flags), "counts": dict(C.counts),
            "notes": C.notes, "extra": {k: v for k, v in C.extra.items() if k != "reconciliation"},
            "identity_assertions_written_this_run": dict(rn.identity.get(comp, {})),
            "counts_from_database": per_source_counts(con, sid) if sid else None, "reconciliation": recon, "mappings_that_need_a_person": C.needs_person}
    spots = {"ncscd": verify_ncscd(rn)} if "ncscd" in chosen else {}
    for key, fn in globals().get("EXTRA_VERIFIERS", {}).items():
        if key in chosen:
            spots[key] = fn(rn)
    summary["spot_checks_values_reread_from_the_source_files"] = spots
    unbalanced = [f"{c}: {k}" for c, v in summary["repositories"].items() for k, e in (v["reconciliation"] or {}).items()
                  if isinstance(e, dict) and "balanced" in e and not e["balanced"]]
    summary["reconciliation_all_balanced"] = not unbalanced
    summary["reconciliation_unbalanced_items"] = unbalanced
    summary["run"]["rejected_bundles_total"] = sum(v["bundles"]["rejected"] for v in summary["repositories"].values())
    bad_spots = {c: v["failed"][:3] for c, v in spots.items() if v["failed"]}
    problems, warnings = [], []
    if finalize_error:
        problems.append(f"loader.finalize (the views) failed after 5 attempts: {finalize_error}")
    if failed:
        problems.append(f"repositories failed: {failed}")
    for comp, msg in no_input.items():
        problems.append(f"{comp}: input missing ({msg})")
    if missing:
        problems.append(f"vocabulary terms missing in nomenclature/vocab: {missing}")
    if summary["run"]["rejected_bundles_total"]:
        problems.append(f"{summary['run']['rejected_bundles_total']} bundles rejected (see repositories.<name>.rejected)")
    if unbalanced and not LIMIT:
        problems.append(f"unbalanced reconciliation items: {unbalanced}")
    if bad_spots:
        problems.append(f"spot checks failed: {bad_spots}")
    for comp, v in summary["repositories"].items():
        if v["extra"].get("manifest_problem"):
            problems.append(f"{comp}: {v['extra']['manifest_problem']}")
        if v["extra"].get("package_errors"):
            problems.append(f"{comp}: packages failed: {v['extra']['package_errors']}")
    summary["problems"], summary["warnings"] = problems, warnings
    # one line per repository: what was seen, what is sample-level, what was loaded, whether everything balances, what needs a person
    head = {}
    for comp, v in summary["repositories"].items():
        ld = v["loaded_this_run"]
        rc = v.get("reconciliation") or {}
        head[comp] = {"seen": {k: n for k, n in list(v.get("seen", {}).items())[:10]}, "sample_level": v.get("sample_level"),
                      "sources": len(v["source_ids"]), "this_run_loaded": {t: ld.get(t, 0) for t in ("site", "sampling_feature", "interval", "sample", "measurement", "external_record", "identity_assertion")},
                      "bundles_rejected": v["bundles"]["rejected"],
                      "reconciliation_balanced": (all(e.get("balanced") for e in rc.values() if isinstance(e, dict) and "balanced" in e) if rc else None),
                      "needs_a_person_items": len(v["mappings_that_need_a_person"])}
    summary["headline"] = head
    Path(a.summary).write_text(json.dumps(summary, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    con.close()
    print(json.dumps({"db_counts": summary["db_counts"], "failed": failed, "not_run_input_missing": no_input, "seconds": summary["run"]["seconds"],
                      "bundles_rejected": {c: v["bundles"]["rejected"] for c, v in summary["repositories"].items()},
                      "reconciliation_all_balanced": summary["reconciliation_all_balanced"],
                      "spot_checks": {c: f"{v['passed']}/{v['checked']}" for c, v in spots.items()}}, indent=1))
    if warnings:
        print("WARNINGS:\n  " + "\n  ".join(warnings), flush=True)
    if problems:
        print("PROBLEMS (exit code 3, so that a job chained with --dependency=afterok does not start):\n  " + "\n  ".join(problems), flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
