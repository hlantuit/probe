"""Recall test of the local model as a verification reviewer (2026-10-27). It reviews round-5 packets with the same evidence the review
agents had (packet record, PANGAEA rows, repository excerpt, the PDF pages' text) and lists what it finds wrong. Scoring against the
planted errors (key kept on the laptop, never on the HPC) and against the round-5 verdicts tells whether it can take over reviews.
  prep (Albedo): python hpc/audit/qwen_review.py prep PACKET_DIR LIST.txt  -> $DATA/audit/qwen_review_in.jsonl
  run:  sbatch -J psdb_qwen_review hpc/jobs/local_llm.sbatch $DATA/audit/qwen_review_in.jsonl $DATA/audit/qwen_review_out.jsonl
  score (laptop): python hpc/audit/qwen_review.py score OUT.jsonl PLANTS.csv VERDICT_DIR BATCHES.csv
"""
import csv
import glob
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

DATA = Path(os.environ.get("DATA", "/path/to/psdb_data"))
SYSTEM = (
    "You check one record of a permafrost sample database against the source it was loaded from, and list every mistake. "
    "The record gives, per measurement: variable_code (our variable), variable_as_given (the source's column), value_as_given, "
    "unit_as_given, value_norm/unit_norm (our normalised value) and normalisation (the rule); plus the sample's depth (positions, "
    "depth_view), its sampling feature and site with lat/lon, uncertainty radius and coords_as_given, and its material. "
    "Some values were deliberately altered: compare every number with the source. Check: (1) each value against the source cell "
    "of the right row and column; (2) value_norm against value_as_given and the stated rule (e.g. identity means equal); (3) the "
    "variable (right quantity, basis: dry or wet, TOC or TC); (4) depth against the source row; (5) location against the source and "
    "coords_as_given; (6) scope: permafrost ground or active layer is in scope; lake or sea water and sediment, rivers, plants and "
    "lab incubations are not.\n"
    "Answer ONLY a JSON list, empty if everything is right: [{\"item\": \"measurement\"|\"row\"|\"depth\"|\"location\"|\"scope\", "
    "\"measurement_id\": \"msr:... or empty\", \"error_class\": \"value_mismatch\"|\"wrong_variable\"|\"wrong_unit_or_factor\"|"
    "\"wrong_row\"|\"wrong_depth\"|\"wrong_location\"|\"out_of_scope\"|\"lost_censoring\"|\"other\", \"verdict\": \"error\"|\"doubtful\", "
    "\"note\": \"short evidence: our value vs the source\"}]")


def pdf_pages(path, pages, cap=12000):
    out = []
    for p in pages[:3]:
        try:
            t = subprocess.run(["pdftotext", "-q", "-layout", "-f", str(p), "-l", str(p), path, "-"], capture_output=True, text=True,
                               timeout=60).stdout
        except Exception:
            t = ""
        out.append(f"--- page {p} ---\n{t}")
    return "\n".join(out)[:cap]


def prep(pdir, listfile):
    names = [l.strip() for l in open(listfile, encoding="utf-8") if l.strip()]
    with open(DATA / "audit" / "qwen_review_in.jsonl", "w", encoding="utf-8") as fo:
        for n in names:
            p = json.load(open(Path(pdir) / f"{n}.json", encoding="utf-8"))
            raw = p.pop("raw", {}) or {}
            for k in ("ages",):
                p.pop(k, None) if not p.get(k) else None
            if raw.get("kind") == "pdf":
                f = raw.get("file") or ""
                f = f if os.path.exists(f) else str(DATA / "pdf" / Path(f).name)
                ev = pdf_pages(f, raw.get("pages") or [])
            else:
                ev = json.dumps(raw, ensure_ascii=False)[:14000]
            rec = json.dumps(p, ensure_ascii=False)[:14000]
            user = f"RECORD:\n{rec}\n\nSOURCE EVIDENCE ({raw.get('kind')}):\n{ev}"
            fo.write(json.dumps({"id": n, "system": SYSTEM, "user": user, "max_tokens": 3000, "thinking": True}, ensure_ascii=False) + "\n")
    print(f"{len(names)} review prompts written")


def parse(t):
    t = t.split("</think>")[-1]
    m = re.search(r"\[.*\]", t, re.S)
    try:
        return json.loads(m.group(0)) if m else []
    except json.JSONDecodeError:
        return None


def score(outf, plantsf, vdir, batchesf):
    ans = {j["id"]: parse(j["text"]) for j in (json.loads(l) for l in open(outf, encoding="utf-8"))}
    plants = list(csv.DictReader(open(plantsf, encoding="utf-8")))
    first = {}
    for r in csv.DictReader(open(batchesf, encoding="utf-8")):
        first.setdefault(r["packet"], int(r["batch"]))
    claude = {}
    for f in glob.glob(str(Path(vdir) / "*.csv")):
        b = int(Path(f).stem.split("_")[-1])
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if first.get(r["packet"]) == b and r["packet"] in ans:
                claude.setdefault(r["packet"], []).append(r)
    unparsed = sum(1 for v in ans.values() if v is None)
    caught = 0
    tested = [pl for pl in plants if pl["packet"] in ans]
    for pl in tested:
        f = ans.get(pl["packet"]) or []
        item = pl["item"].split()[0]
        hit = any((x.get("item") == item or (item == "measurement" and x.get("measurement_id") == pl.get("measurement_id")))
                  and (item != "measurement" or not pl.get("measurement_id") or x.get("measurement_id") == pl.get("measurement_id")) for x in f)
        caught += hit
    planted_pk = {pl["packet"] for pl in plants}
    agree = Counter()
    for pk, f in ans.items():
        if pk in planted_pk or f is None:
            continue
        c_err = any(r["verdict"] == "error" for r in claude.get(pk, []))
        q_err = any(x.get("verdict") == "error" for x in f)
        agree[(c_err, q_err)] += 1
    print(f"packets reviewed {len(ans)}, unparsable answers {unparsed}")
    print(f"planted errors caught: {caught} of {len(tested)} ({100 * caught / max(1, len(tested)):.0f} %; the review agents caught 39 of 40)")
    print("unplanted packets, agents vs local model (error found?):")
    for (ce, qe), n in sorted(agree.items()):
        print(f"  agents {'error' if ce else 'clean':5s} / model {'error' if qe else 'clean':5s}: {n}")


if __name__ == "__main__":
    {"prep": lambda: prep(sys.argv[2], sys.argv[3]), "score": lambda: score(*sys.argv[2:6])}[sys.argv[1]]()
