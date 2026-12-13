"""Screen every literature record with a local open-weight LLM (vLLM, inside the container).

Input  $DATA/text/abstracts.jsonl (fetch_abstracts.py). Output $PSDB/hpc/out/screen_abstracts.jsonl,
one line per record: sample_data (yes | likely | no), families, region, reason. Resumable, in chunks.
The result is checked against Claude's labels on a 50-paper sample before anyone relies on it.
"""
import json
import os
import re
import time
from pathlib import Path

from vllm import LLM, SamplingParams

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
IN, OUT = DATA / "text" / "abstracts.jsonl", PSDB / "hpc" / "out" / "screen_abstracts.jsonl"
FAMILIES = ["ice_content", "isotopes", "chemistry", "carbon", "grain_size", "ages", "pollen", "microbiology",
            "gas", "contaminants", "geotechnical", "thermal"]
SYSTEM = (
    "You screen scientific records for a database of permafrost SAMPLES. A record qualifies when it reports "
    "measurements on individual samples or depth intervals of permafrost or the active layer above it: sediment, "
    "peat, ground ice (wedge, massive, segregated, pore ice), pore water or meltwater, gas, from cores, boreholes "
    "or exposures. Maps, models, remote sensing, ground temperature only, or site averages only do NOT qualify. "
    'Reply with JSON only: {"sample_data": "yes|likely|no", "families": [...], "region": "...", '
    '"reason": "at most 15 words"}. families from: ' + ", ".join(FAMILIES) + "."
)


def parse(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    sd = str(j.get("sample_data", "")).lower()
    return {"sample_data": sd if sd in ("yes", "likely", "no") else "parse_error",
            "families": [f for f in j.get("families", []) if f in FAMILIES] if isinstance(j.get("families"), list) else [],
            "region": str(j.get("region", ""))[:80], "reason": str(j.get("reason", ""))[:160]}


def main():
    done = {json.loads(l)["doc_id"] for l in open(OUT, encoding="utf-8")} if OUT.exists() else set()
    recs = [json.loads(l) for l in open(IN, encoding="utf-8")]
    recs = [r for r in recs if r["doc_id"] not in done and (r["title"] or r["abstract"])]
    print(f"{len(recs)} records to screen with {MODEL}", flush=True)
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=4096,
              gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sp = SamplingParams(temperature=0, max_tokens=160)
    t0, counts = time.time(), {}
    for i in range(0, len(recs), 2000):
        chunk = recs[i:i + 2000]
        prompts = [tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM},
             {"role": "user", "content": f"Title: {r['title']}\nYear: {r['year']}\nAbstract: {(r['abstract'] or '(none)')[:2500]}"}],
            tokenize=False, add_generation_prompt=True, enable_thinking=False) for r in chunk]
        outs = llm.generate(prompts, sp)
        with open(OUT, "a", encoding="utf-8") as f:
            for r, o in zip(chunk, outs):
                j = parse(o.outputs[0].text)
                counts[j["sample_data"]] = counts.get(j["sample_data"], 0) + 1
                f.write(json.dumps({"doc_id": r["doc_id"], **j}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    summary = {"model": MODEL, "screened_this_run": len(recs), "by_answer": counts,
               "seconds": round(time.time() - t0), "out": str(OUT)}
    (PSDB / "hpc" / "out" / "summary_screen_abstracts.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
