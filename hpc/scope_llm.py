"""Optional second opinion on the sources hpc/scope_check.py left 'unclear', from a local open-weight LLM (vLLM, inside the
container; mirrors hpc/screen_abstracts.py: same model, gpu_memory_utilization=0.82, enforce_eager=True).

Input   $PSDB/hpc/out/scope_unclear.jsonl      one digest per unclear source (title, abstract, keywords, parameters,
                                               the first events with device, location and comment, the rules' evidence)
Output  $PSDB/hpc/out/scope_llm.jsonl          source_id, scope, confidence, reason   (resumable)
        $PSDB/hpc/out/summary_scope_llm.json

The model never edits the rule result. Its answers are proposals: check a sample against the digest before trusting them.
  python hpc/scope_llm.py                      classify the unclear sources (needs the vLLM container and a GPU)
  python hpc/scope_llm.py --dry-run 3          print 3 prompts, load nothing
  python hpc/scope_llm.py --merge [--min-confidence high|medium]
        CPU only: writes $PSDB/hpc/out/scope_sources_with_llm.csv = scope_sources.csv with the unclear sources replaced by
        the model's scope where its confidence reaches the minimum (default high); scope_sources.csv itself is untouched.
        Count with it: dashboard/count_compilation.py --scope hpc/out/scope_sources_with_llm.csv
  python hpc/scope_llm.py --selftest           parser tests, no GPU
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
OUT_DIR = PSDB / "hpc" / "out"
IN, OUT = OUT_DIR / "scope_unclear.jsonl", OUT_DIR / "scope_llm.jsonl"
SCOPES = ("permafrost_or_active_layer", "lake", "marine", "other", "unclear")
CONF = {"low": 1, "medium": 2, "high": 3}
SYSTEM = (
    "You decide what was SAMPLED in a scientific dataset, from its metadata, for a database of permafrost samples. "
    "Answer with exactly one class:\n"
    "permafrost_or_active_layer: frozen ground, ground ice (wedge, massive, segregated, pore ice), permafrost sediment, "
    "peat or soil of permafrost terrain or of the active layer above permafrost, subsea permafrost.\n"
    "lake: lake or pond water, lake sediment, lake ice (also thermokarst lakes; a lake core is NOT permafrost).\n"
    "marine: sea water, sea ice, seabed sediment, marine cores, nearshore waters.\n"
    "other: river or groundwater, atmosphere, glacier ice, caves, rocks, vegetation, soils or peat clearly outside "
    "permafrost terrain, models or compilations without samples.\n"
    "unclear: the metadata does not let you decide.\n"
    "A study area in the permafrost region is NOT enough for permafrost_or_active_layer: decide on what was sampled. "
    'Reply with JSON only: {"scope": "<class>", "confidence": "high|medium|low", "reason": "at most 20 words"}.'
)


def user_prompt(u):
    ev = "\n".join("  - " + "; ".join(f"{k}: {v}" for k, v in e.items() if v) for e in u.get("events", []))
    return (f"Title: {u['title']}\nKeywords: {u.get('keywords') or '(none)'}\n"
            f"Abstract: {u.get('abstract') or '(none)'}\nComment: {u.get('comment') or '(none)'}\n"
            f"Related publication: {u.get('related') or '(none)'}\nParameters: {u.get('params') or '(none)'}\n"
            f"Events ({u.get('n_events', 0)} in total, first shown):\n{ev or '  (none)'}\n"
            f"Rule evidence so far (not decisive): {u.get('rule_evidence', '')}")


def parse(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    sc, cf = str(j.get("scope", "")).strip(), str(j.get("confidence", "")).strip().lower()
    return {"scope": sc if sc in SCOPES else "parse_error", "confidence": cf if cf in CONF else "low",
            "reason": str(j.get("reason", ""))[:200]}


def selftest():
    cases = [('{"scope": "lake", "confidence": "high", "reason": "lake core"}', ("lake", "high")),
             ('Sure! {"scope":"marine","confidence":"Medium","reason":"x"} done', ("marine", "medium")),
             ('{"scope": "glacier", "confidence": "high"}', ("parse_error", "high")),
             ("no json at all", ("parse_error", "low")),
             ('{"scope": "permafrost_or_active_layer"}', ("permafrost_or_active_layer", "low"))]
    for txt, (sc, cf) in cases:
        r = parse(txt)
        assert (r["scope"], r["confidence"]) == (sc, cf), (txt, r)
    u = {"title": "T", "events": [{"label": "A1", "COMMENT": "c"}, {"label": ""}], "n_events": 2}
    assert "Events (2 in total" in user_prompt(u) and "label: A1; COMMENT: c" in user_prompt(u)
    print("selftest ok")


def merge(min_conf):
    rows = list(csv.DictReader(open(OUT_DIR / "scope_sources.csv", encoding="utf-8")))
    llm = {}
    if OUT.exists():
        for line in open(OUT, encoding="utf-8"):
            j = json.loads(line)
            llm[j["source_id"]] = j
    n = 0
    for r in rows:
        j = llm.get(r["source_id"])
        if r["scope"] == "unclear" and j and j["scope"] in SCOPES and j["scope"] != "unclear" \
                and CONF.get(j["confidence"], 0) >= CONF[min_conf]:
            r.update({"rule_scope": r.get("rule_scope") or "unclear", "scope": j["scope"], "confidence": "llm_" + j["confidence"],
                      "basis": "llm", "evidence": f"LLM ({j['confidence']}): {j['reason']} | rules said unclear: {r['evidence']}"[:600]})
            n += 1
    fields = list(rows[0].keys()) + (["rule_scope"] if "rule_scope" not in rows[0] else [])
    with open(OUT_DIR / "scope_sources_with_llm.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(rows)
    print(json.dumps({"unclear_replaced_by_llm": n, "min_confidence": min_conf, "file": "scope_sources_with_llm.csv"}))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", type=int, default=0, metavar="N", help="print N prompts and stop")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--min-confidence", default="high", choices=list(CONF))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.merge:
        return merge(a.min_confidence)
    done = {json.loads(l)["source_id"] for l in open(OUT, encoding="utf-8")} if OUT.exists() else set()
    recs = [json.loads(l) for l in open(IN, encoding="utf-8")] if IN.exists() else []
    recs = [r for r in recs if r["source_id"] not in done]
    if a.dry_run:
        for r in recs[:a.dry_run]:
            print("=" * 80, f"\n{SYSTEM}\n---\n{user_prompt(r)}")
        print(f"\n{len(recs)} sources would be classified")
        return
    print(f"{len(recs)} unclear sources to classify with {MODEL}", flush=True)
    if not recs:
        return
    from vllm import LLM, SamplingParams                      # imported here so --dry-run, --merge and --selftest need no GPU
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=6144,
              gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sp = SamplingParams(temperature=0, max_tokens=140)
    t0, counts = time.time(), {}
    for i in range(0, len(recs), 200):
        chunk = recs[i:i + 200]
        prompts = [tok.apply_chat_template([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_prompt(r)}],
                                           tokenize=False, add_generation_prompt=True, enable_thinking=False) for r in chunk]
        outs = llm.generate(prompts, sp)
        with open(OUT, "a", encoding="utf-8") as f:
            for r, o in zip(chunk, outs):
                j = parse(o.outputs[0].text)
                counts[j["scope"]] = counts.get(j["scope"], 0) + 1
                f.write(json.dumps({"source_id": r["source_id"], **j}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    summary = {"model": MODEL, "classified_this_run": len(recs), "by_answer": counts, "seconds": round(time.time() - t0),
               "out": str(OUT)}
    (OUT_DIR / "summary_scope_llm.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
