"""C/N methods pass on the local model (2026-10-27): the source columns the per-record check (cn_record_check.py) and the text pass
(cn_text_pass.py) could not decide are read from the source's own documentation: the PANGAEA data.tab header (abstract, parameter
comments), the Arctic Data Center EML methods, or the paper's text (pdftotext; Elsevier PDFs are read here, on AWI systems, and their
quotes are never written to the files Claude reads). The model answers carbon (TOC or TC) and basis (mass or atomic), each with a
verbatim quote; an answer counts only when its quote is found in the excerpt.
  prep: python hpc/audit/cn_llm.py prep   -> $DATA/audit/cn_llm_in.jsonl (+ cn_llm_ctx.jsonl, the excerpts)
  run:  sbatch -J psdb_cn_llm hpc/jobs/local_llm.sbatch $DATA/audit/cn_llm_in.jsonl $DATA/audit/cn_llm_out.jsonl
  post: python hpc/audit/cn_llm.py post   -> $DATA/audit/cn_llm_decisions.csv and a summary (no Elsevier quotes)
"""
import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
A = DATA / "audit"
KEY = re.compile(r"C\s*/\s*N|C\s*:\s*N|carbon[- ]to[- ]nitrogen|atomic|molar|elemental anal|\bTOC\b|total organic carbon|total carbon|"
                 r"organic carbon|\bTC\b|acidif|\bHCl\b|carbonate|vario|\bLECO\b|\bCNS\b|weight ratio|mass ratio", re.I)
SYSTEM = ("You read excerpts from the documentation of a scientific dataset or paper and say how one of its carbon/nitrogen ratio "
          "columns is defined. Answer ONLY a JSON object: {\"carbon\": \"TOC\"|\"TC\"|\"unknown\", \"carbon_quote\": \"...\", "
          "\"basis\": \"mass\"|\"atomic\"|\"unknown\", \"basis_quote\": \"...\"}.\n"
          "carbon: TOC if the ratio uses organic carbon (TOC, Corg, SOC, carbon measured after removing carbonate with acid); TC if it "
          "uses total carbon (TC, Ctot, carbon by combustion without acid treatment). basis: atomic if the text says molar, atomic or "
          "mol/mol; mass if it says weight or mass ratio, or that the ratio was computed from weight percentages. Each quote must be "
          "copied word for word from the excerpts and must support the answer. If the excerpts do not say, answer unknown with an "
          "empty quote. Do not guess from what is usual.")


def source_text(c, src):
    doi, local = c.execute("SELECT doi, local_copy FROM source WHERE source_id = ?", (src,)).fetchone() or (None, None)
    m = re.match(r"src:pangaea:(\d+)$", src)
    if m:
        f = ROOT / "harvest_databases" / "raw" / "pangaea" / m.group(1) / "data.tab"
        return f.read_text(encoding="utf-8", errors="replace").split("*/", 1)[0] if f.exists() else "", doi
    p = None
    for base in (ROOT / (local or "-"), DATA / (local or "-"), Path(local or "-")):
        if base.exists():
            p = base
            break
    if not p:
        return "", doi
    if p.suffix.lower() == ".xml":
        t = p.read_text(encoding="utf-8", errors="replace")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)), doi
    if p.suffix.lower() == ".pdf":
        try:
            return subprocess.run(["pdftotext", "-q", str(p), "-"], capture_output=True, text=True, timeout=120).stdout, doi
        except Exception:
            return "", doi
    return "", doi


def excerpts(text, cap=9000):
    spans = []
    for m in KEY.finditer(text):
        a, b = max(0, m.start() - 350), min(len(text), m.end() + 350)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    out, n = [], 0
    for a, b in spans:
        s = re.sub(r"\s+", " ", text[a:b]).strip()
        if n + len(s) > cap:
            break
        out.append(s)
        n += len(s)
    return "\n...\n".join(out)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def is_elsevier(src, doi):
    return "10.1016/" in f"{src} {doi or ''}".lower()


def prep():
    c = sqlite3.connect(f"file:{ROOT / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    rows = [r for r in csv.DictReader(open(A / "cn_text_pass.csv", encoding="utf-8")) if r["status"] != "decided"]
    n = 0
    with open(A / "cn_llm_in.jsonl", "w", encoding="utf-8") as fi, open(A / "cn_llm_ctx.jsonl", "w", encoding="utf-8") as fc:
        cache = {}
        for i, r in enumerate(rows):
            src = r["source_id"]
            if src not in cache:
                cache[src] = source_text(c, src)
            text, doi = cache[src]
            ex = excerpts(text)
            cid = f"cn{i:03d}"
            fc.write(json.dumps({"id": cid, "source_id": src, "variable_as_given": r["variable_as_given"], "stored_code": r["stored_code"],
                                 "n_records": r["n_records"], "status": r["status"], "excerpt": ex, "elsevier": is_elsevier(src, doi),
                                 "carbon_in_source": r["carbon_in_source"]}, ensure_ascii=False) + "\n")
            if not ex:
                continue
            user = (f"Ratio column: {r['variable_as_given']}\nCarbon variables this source reports: {r['carbon_in_source']}\n\n"
                    f"Excerpts:\n{ex}")
            fi.write(json.dumps({"id": cid, "system": SYSTEM, "user": user, "max_tokens": 400, "thinking": False}, ensure_ascii=False) + "\n")
            n += 1
    print(f"{len(rows)} open columns, {n} with documentation text to read")


def post():
    ctx = {j["id"]: j for j in (json.loads(l) for l in open(A / "cn_llm_ctx.jsonl", encoding="utf-8"))}
    ans = {j["id"]: j["text"] for j in (json.loads(l) for l in open(A / "cn_llm_out.jsonl", encoding="utf-8"))} \
        if (A / "cn_llm_out.jsonl").exists() else {}
    out = []
    for cid, x in ctx.items():
        t = ans.get(cid, "")
        t = t.split("</think>")[-1]
        m = re.search(r"\{.*\}", t, re.S)
        try:
            j = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            j = {}
        ex = norm(x["excerpt"])
        ok = lambda q: bool(q) and len(norm(q)) >= 8 and norm(q) in ex
        carbon = j.get("carbon", "unknown") if ok(j.get("carbon_quote")) else "unknown"
        basis = j.get("basis", "unknown") if ok(j.get("basis_quote")) else "unknown"
        need_c, need_b = "carbon" in x["status"], "basis" in x["status"]
        got_c = carbon in ("TOC", "TC") or not need_c
        got_b = basis in ("mass", "atomic") or not need_b
        if not x["excerpt"]:
            status = "no documentation text found"
        elif got_c and got_b:
            status = "decided from the text"
        else:
            status = "still open: " + ", ".join(k for k, g in (("carbon", got_c), ("basis", got_b)) if not g)
        code = ""
        if status == "decided from the text":
            if basis == "atomic":
                code = "cn_ratio_atomic"
            elif carbon == "TC" or (not need_c and "tc_tn" in x["stored_code"]):
                code = "tc_tn_ratio_mass"
            elif carbon == "TOC" or not need_c:
                code = "toc_tn_ratio_mass" if basis in ("mass", "unknown") else x["stored_code"]
        priv = x["elsevier"]
        out.append({"id": cid, "source_id": x["source_id"], "variable_as_given": x["variable_as_given"], "stored_code": x["stored_code"],
                    "n_records": x["n_records"], "carbon": carbon, "basis": basis, "status": status, "decided_code": code,
                    "agrees": ("yes" if code == x["stored_code"] else "NO") if code else "",
                    "carbon_quote": "(Elsevier text: quote kept on AWI systems)" if priv and carbon != "unknown" else (j.get("carbon_quote") or "")[:200],
                    "basis_quote": "(Elsevier text: quote kept on AWI systems)" if priv and basis != "unknown" else (j.get("basis_quote") or "")[:200]})
    with open(A / "cn_llm_decisions.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), lineterminator="\n")
        w.writeheader(); w.writerows(out)
    from collections import Counter
    st = Counter(o["status"] for o in out)
    print(f"{len(out)} columns ({sum(int(o['n_records']) for o in out)} records):")
    for k, v in st.most_common():
        print(f"  {v:3d} columns, {sum(int(o['n_records']) for o in out if o['status'] == k):5d} records  {k}")
    dis = [o for o in out if o["agrees"] == "NO"]
    print(f"decided and disagreeing with the stored code: {len(dis)} columns, {sum(int(o['n_records']) for o in dis)} records")
    for o in dis:
        print(f"  {o['source_id']} | {o['variable_as_given'][:40]} | {o['stored_code']} -> {o['decided_code']} | C: {o['carbon_quote'][:90]} | "
              f"basis: {o['basis_quote'][:90]}")


if __name__ == "__main__":
    {"prep": prep, "post": post}[sys.argv[1]]()
