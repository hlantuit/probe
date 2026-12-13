"""Profile downloaded tables (CSV / TSV / tab / XLSX, and the same inside zip archives) so that the generic adapters can be chosen.

For every table: delimiter, header row, columns, rows, and the ROLES the columns play (sample id, site/core id, lat, lon,
depth top / bottom, ice content, isotopes, carbon, grain size, ages, dates ...). Files are then grouped into layout
clusters (Jaccard similarity of the normalised column names) and given a coarse archetype
(wide sample table, long format, borehole interval log, site table, time series, PANGAEA .tab, MIxS biosample, ...).
Standard library only; openpyxl is used for XLSX when it is installed, otherwise a small built-in reader.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import discovery_lib as L

ROLE_PATTERNS = [
    ("sample_id", r"^(sample|specimen|igsn|lab)[_ ]?(id|name|no|number|code|label)?$|^sample$|sample_?id|sampleid|^id$|^sid$"),
    ("site_core_id", r"(core|borehole|bore_hole|bh|site|profile|pit|hole|location|station|exposure|section|transect|well|plot)[_ ]?(id|name|no|number|code)?$|^(site|core|borehole|bh|hole|pit|profile)$"),
    ("lat", r"^lat(itude)?([_ ]?(dd|deg|decimal))?$|^y$|northing|^latitude"),
    ("lon", r"^lon(g|gitude)?([_ ]?(dd|deg|decimal))?$|^x$|easting|^longitude"),
    ("depth_top", r"depth.*(top|from|upper|start|min)|(top|upper|from|start)[_ ]?depth|^from$|^top$|depth_?1$"),
    ("depth_bottom", r"depth.*(bottom|bot|to|lower|end|max)|(bottom|bot|lower|to|end)[_ ]?depth|^to$|^bottom$|depth_?2$"),
    ("depth", r"^depth|depth[_ ]|[_ ]depth|^z$|^elevation"),
    ("ice_content", r"ice[_ ]?content|excess[_ ]?ice|volumetric|gravimetric|moisture|water[_ ]?content|\bwc\b|ice[_ ]?(vol|wt)|cryostructure|ice[_ ]?type|visible[_ ]?ice"),
    ("isotopes", r"d18o|δ18o|d2h|δ2h|^dd$|deuterium|d[_ ]?excess|dxs|delta[_ ]?(18|2)|18o|\bd_?o\b"),
    ("carbon", r"\btoc\b|\btn\b|\btc\b|c[_/]?n[_ ]?ratio|organic[_ ]?c|\bsoc\b|\bdoc\b|d13c|δ13c|bulk[_ ]?dens|carbon|nitrogen|loss[_ ]?on[_ ]?ignition|\bloi\b"),
    ("grain_size", r"sand|silt|clay|grain|texture|gravel|d50|particle|psd"),
    ("age", r"\bage\b|14c|radiocarbon|\bbp\b|cal[_ ]?(bp|yr)|osl|lab[_ ]?code|uncalibrated|\bc14\b"),
    ("date_time", r"date|year|time|day|month"),
    ("temperature", r"temp|°c|degc|deg_c"),
    ("chemistry", r"^ph$|conductiv|salinity|\bec\b|^ca$|^mg$|^na$|^k$|^cl$|so4|hco3|alkalin|\bions?\b|anion|cation|\bdic\b|\bhg\b|mercury|metal|\bfe\b|\bmn\b"),
    ("description", r"descr|lithology|stratigraph|remark|comment|note|soil[_ ]?type|material|unit|facies|horizon"),
    ("taxa_bio", r"taxon|species|genus|otu|asv|16s|pollen|abundance|count|biomass|cell"),
    ("env_mixs", r"env_biome|env_feature|env_material|env_medium|lat_lon|geo_loc_name|collection_date|isolation_source|biome|feature"),
    ("parameter", r"^(parameter|variable|analyte|measurement|measure|property|determinand|test)$"),
    ("value", r"^(value|result|val|measurement_value|concentration)$"),
    ("unit", r"^(unit|units|uom)$"),
]
ROLE_RX = [(n, re.compile(p, re.I)) for n, p in ROLE_PATTERNS]


def norm_col(c):
    c = L.ascii_fold(str(c)).lower().strip()
    c = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", c)           # drop units in brackets
    c = re.sub(r"[^a-z0-9]+", "_", c).strip("_")
    return c


def roles_of(cols):
    found = Counter()
    for c in cols:
        n = norm_col(c)
        if not n:
            continue
        for role, rx in ROLE_RX:
            if rx.search(n):
                found[role] += 1
                break
    return found


def _is_num(s):
    s = (s or "").strip().replace(",", ".")
    if not s:
        return False
    try:
        float(s)
        return True
    except ValueError:
        return bool(re.fullmatch(r"[<>~±-]?\s*\d+(\.\d+)?", s))


def header_index(rows):
    """Index of the header row among the first rows: first row with >=2 filled cells, mostly non-numeric text."""
    for i, r in enumerate(rows[:40]):
        cells = [c for c in r if c not in (None, "")]
        if len(cells) < 2:
            continue
        txt = [c for c in cells if isinstance(c, str) and re.search(r"[A-Za-zÀ-ÿ]", c) and not _is_num(c)]
        if len(txt) >= max(2, 0.6 * len(cells)):
            return i
    return 0


def archetype(cols, roles, n_sheets=1, pangaea=False):
    ncols = len(cols)
    if pangaea:
        return "pangaea_tab"
    if roles.get("env_mixs", 0) >= 3:
        return "mixs_biosample"
    if roles.get("parameter") and roles.get("value"):
        return "long_parameter_value"
    meas = sum(roles.get(k, 0) for k in ("ice_content", "isotopes", "carbon", "grain_size", "age", "chemistry", "taxa_bio"))
    if roles.get("depth_top") and roles.get("depth_bottom"):
        return "interval_log" if meas < 3 else "wide_sample_table_intervals"
    if (roles.get("sample_id") or roles.get("depth")) and meas >= 2:
        return "wide_sample_table"
    if roles.get("date_time") and roles.get("temperature") and not roles.get("depth_top"):
        return "time_series"
    if roles.get("lat") and roles.get("lon") and not (roles.get("depth") or roles.get("depth_top")):
        return "site_table"
    if roles.get("depth") and meas:
        return "depth_profile"
    if ncols <= 2:
        return "other"
    return "other_tabular"


# --------------------------------------------------------------------------------------------- text tables
def _decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):                       # utf-16 only with a byte order mark (otherwise it decodes anything)
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeError:
            pass
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError as e:
        if e.start >= len(raw) - 4:                                  # the head was cut inside a multibyte character
            return raw[:e.start].decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("cp1252"), "cp1252"
    except UnicodeError:
        return raw.decode("latin-1", "replace"), "latin-1"


def profile_text(raw_head, total_bytes, line_count):
    text, enc = _decode(raw_head)
    lines = text.splitlines()
    pangaea, start = False, 0
    if lines and lines[0].lstrip().startswith("/*"):
        for i, ln in enumerate(lines[:2000]):
            if "*/" in ln:
                pangaea, start = True, i + 1
                break
    body = [ln for ln in lines[start:start + 400] if ln.strip()]
    if not body:
        return None
    best, bestn = ",", 0
    for d in ("\t", ";", ",", "|"):
        counts = [ln.count(d) for ln in body[:30]]
        if counts and max(counts) > 0:
            mode = Counter(counts).most_common(1)[0]
            score = mode[0] * mode[1] if mode[0] > 0 else 0
            if score > bestn:
                best, bestn = d, score
    rows = list(csv.reader(body[:60], delimiter=best))
    hi = header_index(rows)
    cols = [c.strip() for c in rows[hi]] if rows else []
    return {"encoding": enc, "delimiter": {"\t": "tab", ";": "semicolon", ",": "comma", "|": "pipe"}[best], "header_row": start + hi + 1,
            "columns": cols, "pangaea": pangaea, "n_rows": max(0, line_count - (start + hi + 1)),
            "sample_row": rows[hi + 1] if len(rows) > hi + 1 else []}


def profile_csv_file(path):
    p = Path(path)
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(400_000)
    n = 0
    if size <= 80_000_000:
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                n += chunk.count(b"\n")
    else:
        n = int(size / max(1, len(head) / max(1, head.count(b"\n"))))
    prof = profile_text(head, size, n)
    if not prof:
        return None
    return {"sheets": [{"name": "", **prof}], "n_sheets": 1, "pangaea": prof["pangaea"]}


# --------------------------------------------------------------------------------------------- xlsx
def _col_idx(ref):
    m = re.match(r"([A-Z]+)", ref)
    n = 0
    for ch in m.group(1):
        n = n * 26 + ord(ch) - 64
    return n - 1


def xlsx_sheets_builtin(path, max_rows=60):
    out = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        ss = []
        if "xl/sharedStrings.xml" in names:
            for ev, el in ET.iterparse(z.open("xl/sharedStrings.xml")):
                if el.tag.endswith("}si"):
                    ss.append("".join(t.text or "" for t in el.iter() if t.tag.endswith("}t")))
                    el.clear()
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                rels[r.get("Id")] = r.get("Target")
        for i, sh in enumerate([e for e in wb.iter() if e.tag.endswith("}sheet")][:25]):
            rid = sh.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target = rels.get(rid) or f"worksheets/sheet{i + 1}.xml"
            target = target.lstrip("/")
            part = target if target.startswith("xl/") else "xl/" + target
            if part not in names:
                continue
            rows, n_rows, ncols = [], 0, 0
            for ev, el in ET.iterparse(z.open(part), events=("end",)):
                if el.tag.endswith("}row"):
                    n_rows += 1
                    if len(rows) < max_rows:
                        cells = {}
                        for c in el:
                            if not c.tag.endswith("}c"):
                                continue
                            v = None
                            t = c.get("t")
                            ve = next((x for x in c if x.tag.endswith("}v")), None)
                            if t == "s" and ve is not None and ve.text and ve.text.isdigit() and int(ve.text) < len(ss):
                                v = ss[int(ve.text)]
                            elif t == "inlineStr":
                                v = "".join(x.text or "" for x in c.iter() if x.tag.endswith("}t"))
                            elif ve is not None:
                                v = ve.text
                            if v is not None:
                                cells[_col_idx(c.get("r", "A1"))] = v
                        if cells:
                            ncols = max(ncols, max(cells) + 1)
                            rows.append([cells.get(k, "") for k in range(max(cells) + 1)])
                    el.clear()
            out.append({"name": sh.get("name"), "rows": rows, "n_rows": n_rows, "ncols": ncols})
    return out


def profile_xlsx_file(path):
    sheets = []
    try:
        import openpyxl                                              # type: ignore
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets[:25]:
            rows = []
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                if i >= 60:
                    break
                rows.append([("" if v is None else str(v)) for v in r])
            sheets.append({"name": ws.title, "rows": rows, "n_rows": ws.max_row or len(rows), "ncols": ws.max_column or 0})
        wb.close()
    except ImportError:
        sheets = xlsx_sheets_builtin(path)
    out = []
    for sh in sheets:
        rows = [[c for c in r] for r in sh["rows"]]
        if not rows:
            out.append({"name": sh["name"], "columns": [], "n_rows": 0, "header_row": 0, "delimiter": "", "encoding": "", "sample_row": []})
            continue
        hi = header_index(rows)
        cols = [str(c).strip() for c in rows[hi]]
        while cols and not cols[-1]:
            cols.pop()
        out.append({"name": sh["name"], "columns": cols, "n_rows": max(0, int(sh["n_rows"]) - hi - 1), "header_row": hi + 1,
                    "delimiter": "", "encoding": "", "sample_row": rows[hi + 1] if len(rows) > hi + 1 else []})
    return {"sheets": out, "n_sheets": len(out), "pangaea": False}


# --------------------------------------------------------------------------------------------- driver
def profile_file(path, display=None):
    """One row per (file, sheet) as dicts, or [] when the file cannot be profiled."""
    p = Path(path)
    ext = L.ext_of(p.name)
    rows = []
    try:
        if ext in ("xlsx", "xlsm"):
            prof = profile_xlsx_file(p)
        elif ext in ("csv", "tsv", "tab", "txt", "dat"):
            prof = profile_csv_file(p)
        else:
            return rows
    except Exception as e:                                          # unreadable workbook, odd encoding ...
        return [{"file": display or str(p), "ext": ext, "bytes": p.stat().st_size, "error": L.short_exc(e, 160)}]
    if not prof:
        return rows
    for sh in prof["sheets"]:
        cols = sh.get("columns") or []
        roles = roles_of(cols)
        rows.append({"file": display or str(p), "ext": ext, "bytes": p.stat().st_size, "sheet": sh.get("name") or "",
                     "n_sheets": prof["n_sheets"], "n_rows": sh.get("n_rows", 0), "n_cols": len(cols),
                     "delimiter": sh.get("delimiter", ""), "encoding": sh.get("encoding", ""), "header_row": sh.get("header_row", ""),
                     "archetype": archetype(cols, roles, prof["n_sheets"], prof.get("pangaea")),
                     "roles": ";".join(f"{k}:{v}" for k, v in sorted(roles.items())), "columns": cols,
                     "sample_row": sh.get("sample_row", [])})
    return rows


def cluster_layouts(rows, threshold=0.6):
    """Greedy clustering of (file, sheet) rows by Jaccard similarity of their normalised column sets."""
    clusters = []
    for r in rows:
        cols = {norm_col(c) for c in r.get("columns", []) if norm_col(c)}
        if len(cols) < 3:
            r["cluster"] = ""
            continue
        for cl in clusters:
            inter = len(cols & cl["cols"])
            union = len(cols | cl["cols"])
            if union and inter / union >= threshold:
                cl["members"].append(r)
                cl["cols"] |= cols if len(cl["cols"]) < 60 else set()
                cl["colcount"].update(cols)
                break
        else:
            clusters.append({"cols": set(cols), "members": [r], "colcount": Counter(cols)})
    out = []
    for i, cl in enumerate(sorted(clusters, key=lambda c: -len(c["members"])), 1):
        cid = f"L{i:03d}"
        for m in cl["members"]:
            m["cluster"] = cid
        mem = cl["members"]
        n = len(mem)
        roles = Counter()
        for m in mem:
            for kv in (m.get("roles") or "").split(";"):
                if kv:
                    roles[kv.split(":")[0]] += 1
        out.append({"cluster": cid, "n_tables": n, "n_files": len({m["file"] for m in mem}),
                    "repos": ";".join(sorted({m.get("repo", "") for m in mem if m.get("repo")})),
                    "archetype": Counter(m["archetype"] for m in mem).most_common(1)[0][0],
                    "median_cols": sorted(m["n_cols"] for m in mem)[n // 2], "rows_total": sum(int(m["n_rows"] or 0) for m in mem),
                    "role_coverage": ";".join(f"{k}:{v}/{n}" for k, v in roles.most_common()),
                    "common_columns": "; ".join(c for c, k in cl["colcount"].most_common(24) if k >= max(1, n * 0.5)),
                    "example_file": mem[0]["file"], "example_columns": "; ".join(mem[0]["columns"][:30])})
    return out
