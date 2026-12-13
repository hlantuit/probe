"""Optional metadata-only second opinion on the 'possible' pairs of hpc/out/linkage_review.csv, from a local open-weight LLM (vLLM inside the
container; same model and settings as hpc/scope_llm.py and hpc/screen_abstracts.py: Qwen3-32B, tensor parallel 2, gpu_memory_utilization 0.82,
enforce_eager).

What the model sees: labels, site names, feature types, source titles, coordinates and uncertainties, the distance, dates, campaigns, the
number of samples and their depth range, the NAMES of the measured variables, and the rule evidence in words. What it never sees: a measured
value. What it writes: a verdict (same | different | unsure), a confidence and a reason of at most 25 words. Nothing is asserted from the
model alone: the answers go to hpc/out/linkage_llm.jsonl and into the extra columns llm_verdict / llm_confidence / llm_reason of
hpc/out/linkage_review_llm.csv (a copy of linkage_review.csv; the original is never changed). A person decides.

  python hpc/linkage_llm.py --prepare [--max N] [--include-samples]   CPU: linkage_review.csv -> linkage_possible.jsonl (best scores first)
  python hpc/linkage_llm.py --run                                      GPU, inside the vLLM container: digests -> linkage_llm.jsonl (resumable)
  python hpc/linkage_llm.py --merge                                    CPU: linkage_review.csv + answers -> linkage_review_llm.csv
  python hpc/linkage_llm.py --dry-run 3 | --selftest                   print 3 prompts / parser tests, no GPU
Albedo: sbatch hpc/jobs/linkage_llm.sbatch  (runs the three steps; after hpc/jobs/linkage.sbatch has written the review list)
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

PSDB = Path(os.environ.get("PSDB", Path(__file__).resolve().parents[1]))
DATA = Path(os.environ.get("DATA", PSDB / "hpc" / "out"))
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
OUT_DIR = Path(os.environ.get("LINKAGE_OUT", PSDB / "hpc" / "out"))
REVIEW, DIGEST, ANS, MERGED = (OUT_DIR / "linkage_review.csv", OUT_DIR / "linkage_possible.jsonl", OUT_DIR / "linkage_llm.jsonl",
                               OUT_DIR / "linkage_review_llm.csv")
VERDICTS = ("same", "different", "unsure")
CONF = ("high", "medium", "low")
SYSTEM = (
    "You compare two database records that might describe the SAME physical sampling feature (a core, borehole, soil pit, exposure or "
    "ice body) or the same locality, reported by two different sources. Decide from the METADATA only; you are never shown measured "
    "values. Answer with exactly one verdict:\n"
    "same: the two records are very probably one physical feature (same site and label, or the same feature under another label/spelling, "
    "positions that agree within their uncertainty, compatible dates, sources that belong together).\n"
    "different: they are probably distinct features (different labels at the same place are usually neighbouring cores, not one core; "
    "different dates years apart; positions that disagree by far more than their uncertainty without a reason).\n"
    "unsure: the metadata does not let you decide.\n"
    "Neighbouring cores of one site, a site summary against one of its cores, and records that merely share a campaign are NOT the same. "
    'Reply with JSON only: {"verdict": "same|different|unsure", "confidence": "high|medium|low", "reason": "at most 25 words"}.')


def digest(row):
    keep = ("review_id", "level", "a_label", "b_label", "a_type", "b_type", "a_source_titles", "b_source_titles", "a_lat", "a_lon", "a_unc_m",
            "b_lat", "b_lon", "b_unc_m", "distance_m", "combined_unc_m", "a_date", "b_date", "a_campaign", "b_campaign", "a_n_samples",
            "b_n_samples", "a_depth_range_m", "b_depth_range_m", "a_variables", "b_variables", "label_tier", "depth_match", "evidence",
            "conflict_note", "why_not_asserted", "score_bits")
    return {k: row.get(k, "") for k in keep}


def user_prompt(d):
    def side(x):
        return (f"  label: {d[x + '_label']}\n  type: {d[x + '_type']}\n  source: {d[x + '_source_titles'] or '(unknown)'}\n"
                f"  position: {d[x + '_lat']}, {d[x + '_lon']} (uncertainty {d[x + '_unc_m']} m)\n  date: {d[x + '_date'] or '(none)'}   "
                f"campaign: {d[x + '_campaign'] or '(none)'}\n  samples: {d[x + '_n_samples']} (depth range {d[x + '_depth_range_m'] or 'n/a'} m)\n"
                f"  measured variables: {d[x + '_variables'] or '(none listed)'}")
    ev = d.get("evidence", "")
    try:
        ev = "; ".join(json.loads(ev))
    except (ValueError, TypeError):
        pass
    return (f"Level: {d['level']}\nRecord A\n{side('a')}\nRecord B\n{side('b')}\n"
            f"Distance between the positions: {d['distance_m']} m (combined uncertainty {d['combined_unc_m']} m)\n"
            f"Name agreement found by the rules: {d['label_tier'] or 'none'}; depth match: {d['depth_match'] or 'n/a'}\n"
            f"Rule evidence: {ev[:900]}\nWhat disagrees: {d['conflict_note'] or 'nothing noted'}\n"
            f"Why the rules did not assert it: {d['why_not_asserted']}")


def parse(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    v, c = str(j.get("verdict", "")).strip().lower(), str(j.get("confidence", "")).strip().lower()
    return {"verdict": v if v in VERDICTS else "parse_error", "confidence": c if c in CONF else "low", "reason": str(j.get("reason", ""))[:240]}


def selftest():
    cases = [('{"verdict": "same", "confidence": "high", "reason": "same label and place"}', ("same", "high")),
             ('Sure! {"verdict":"Different","confidence":"Medium","reason":"x"} done', ("different", "medium")),
             ('{"verdict": "maybe"}', ("parse_error", "low")), ("no json", ("parse_error", "low")),
             ('{"verdict": "unsure", "confidence": "certain"}', ("unsure", "low"))]
    for txt, (v, c) in cases:
        r = parse(txt)
        assert (r["verdict"], r["confidence"]) == (v, c), (txt, r)
    row = {"review_id": "rev:1", "level": "sampling_feature", "a_label": "BK-8", "b_label": "BK8", "a_type": "core", "b_type": "core",
           "a_source_titles": "t1", "b_source_titles": "t2", "a_lat": 71.6, "a_lon": 129.4, "a_unc_m": 10, "b_lat": 71.6, "b_lon": 129.4,
           "b_unc_m": 10, "distance_m": 5, "combined_unc_m": 20, "evidence": json.dumps(["label_match:1"]), "conflict_note": "", "why_not_asserted": "x",
           "label_tier": "1_normalised_equal", "depth_match": "", "a_n_samples": 3, "b_n_samples": 3}
    p = user_prompt(digest(row))
    assert "BK-8" in p and "Record B" in p and "label_match:1" in p
    assert not re.search(r"value_num|value_as_given", p)
    print("selftest ok")


def prepare(max_n, include_samples):
    rows = list(csv.DictReader(open(REVIEW, encoding="utf-8")))
    rows = [r for r in rows if include_samples or r["level"] != "sample"]
    rows.sort(key=lambda r: -float(r["score_bits"] or 0))
    rows = rows[:max_n]
    with open(DIGEST, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(digest(r), ensure_ascii=False) + "\n")
    print(json.dumps({"digests": len(rows), "file": str(DIGEST)}))


def run(dry):
    done = {json.loads(l)["review_id"] for l in open(ANS, encoding="utf-8")} if ANS.exists() else set()
    recs = [json.loads(l) for l in open(DIGEST, encoding="utf-8")] if DIGEST.exists() else []
    recs = [r for r in recs if r["review_id"] not in done]
    if dry:
        for r in recs[:dry]:
            print("=" * 80, f"\n{SYSTEM}\n---\n{user_prompt(r)}")
        print(f"\n{len(recs)} pairs would be screened")
        return
    print(f"{len(recs)} possible pairs to screen with {MODEL}", flush=True)
    if not recs:
        return
    from vllm import LLM, SamplingParams                      # imported here so --prepare, --merge, --dry-run and --selftest need no GPU
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=6144, gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sp = SamplingParams(temperature=0, max_tokens=120)
    t0, counts = time.time(), {}
    for i in range(0, len(recs), 200):
        chunk = recs[i:i + 200]
        prompts = [tok.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_prompt(r)}],
                                           tokenize=False, add_generation_prompt=True, enable_thinking=False) for r in chunk]
        outs = llm.generate(prompts, sp)
        with open(ANS, "a", encoding="utf-8") as f:
            for r, o in zip(chunk, outs):
                j = parse(o.outputs[0].text)
                counts[j["verdict"]] = counts.get(j["verdict"], 0) + 1
                f.write(json.dumps({"review_id": r["review_id"], **j}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    (OUT_DIR / "summary_linkage_llm.json").write_text(json.dumps({"model": MODEL, "screened_this_run": len(recs), "by_verdict": counts,
                                                                  "seconds": round(time.time() - t0), "out": str(ANS)}, indent=1))


def merge():
    ans = {}
    if ANS.exists():
        for line in open(ANS, encoding="utf-8"):
            j = json.loads(line)
            ans[j["review_id"]] = j
    with open(REVIEW, encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames
        rows = list(rd)
    n = 0
    for r in rows:
        j = ans.get(r["review_id"])
        if j:
            r["llm_verdict"], r["llm_confidence"], r["llm_reason"] = j["verdict"], j["confidence"], j["reason"]
            n += 1
    with open(MERGED, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    by = {}
    for r in rows:
        if r["llm_verdict"]:
            by[r["llm_verdict"]] = by.get(r["llm_verdict"], 0) + 1
    print(json.dumps({"rows": len(rows), "with_llm_verdict": n, "by_verdict": by, "file": str(MERGED)}))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--dry-run", type=int, default=0, metavar="N")
    ap.add_argument("--max", type=int, default=20000)
    ap.add_argument("--include-samples", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.prepare:
        return prepare(a.max, a.include_samples)
    if a.merge:
        return merge()
    if a.run or a.dry_run:
        return run(a.dry_run)
    ap.print_help()


if __name__ == "__main__":
    main()
