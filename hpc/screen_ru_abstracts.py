"""Screen the Russian grey-literature inventory (title + abstract/snippets) with the local LLM (vLLM in the container).

Question per record: does the DOCUMENT likely contain sample-level permafrost data, meaning tables or lists of samples
with depths and field or laboratory values?  Answer yes | likely | no, plus data families, region and a one-line reason.

Input   harvest_grey_ru/inventory_all.csv (ru_inventory.py) + harvest_grey_ru/data/inventory_text.jsonl (abstracts, snippets).
        Only records the keyword prefilter passed (strong, weak) are screened; the 'none' rows stay unscreened by design.
Output  $PSDB/hpc/out/screen_ru_abstracts.jsonl, one line per record: doc_id 'ru:<id>', id, corpus 'ru', sample_data,
        families, region, reason.  Resumable (records already in the file are skipped), written in chunks.
Run     sbatch hpc/jobs/screen_ru_abstracts.sbatch   (GPU: 2 x A100, Qwen3-32B, same settings as screen_abstracts.py)
Local   python hpc/screen_ru_abstracts.py --dry-run 5     prints prompts and sizes, never imports vllm
Records with only a title (dissercat, RSL without quotes) are judged on title + document type: the answer is then 'likely' at
best unless the title itself names samples. The result is checked against Claude's labels on a sample before anyone relies on it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ru_common as C  # noqa: E402

PSDB = Path(os.environ.get("PSDB") or C.ROOT)
DATA = Path(os.environ.get("DATA") or (C.ROOT / "_local_data"))
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
INV, SIDE = C.GREY / "inventory_all.csv", C.GREY / "data" / "inventory_text.jsonl"
OUT = PSDB / "hpc" / "out" / "screen_ru_abstracts.jsonl"
FAMILIES = ["ice_content", "isotopes", "chemistry", "carbon", "grain_size", "ages", "pollen", "microbiology",
            "gas", "contaminants", "geotechnical", "thermal"]
SYSTEM = (
    "You screen records of Russian and Soviet grey literature (theses, thesis summaries called autoreferat, journal articles, "
    "books, reports) for a database of permafrost SAMPLES. The title and abstract are mostly in Russian. Decide whether the "
    "DOCUMENT likely contains sample-level data: tables or lists that give values for individual samples, cores, boreholes "
    "(скважины), pits (шурфы), outcrops (обнажения, разрезы) or depth intervals of frozen ground, ground ice, the active layer "
    "or permafrost-affected soils, with depths and field or laboratory measurements: ice content (льдистость, влажность), "
    "cryostructure, grain size, salinity and water chemistry, stable isotopes (δ18O, δD), radiocarbon and other ages, organic "
    "carbon, pollen, gas, microbiology, contaminants, geotechnical or thermal properties. "
    "Geocryology, Quaternary geology and permafrost soil theses usually carry such tables in chapters or appendices; an article "
    "qualifies when it says that samples, sections, cores or boreholes were analysed. Pure theory, modelling, remote sensing, "
    "mapping, engineering design, construction technology, economics, glaciers, sea ice, oil and gas drilling, and studies of "
    "ground temperature alone do NOT qualify. If only a title is given, judge from the title and the document type; answer "
    "'yes' only when the text itself names samples or data tables, 'likely' when field or laboratory study of permafrost is "
    "implied, 'no' otherwise. "
    'Reply with JSON only: {"sample_data": "yes|likely|no", "families": [...], "region": "...", '
    '"reason": "at most 15 words, in English"}. families from: ' + ", ".join(FAMILIES) + "."
)
KIND_NOTE = {"autoreferat": "autoreferat (summary of a thesis)", "dissertation": "dissertation (thesis)",
             "article": "journal article", "monograph": "book / monograph", "report": "report"}


def build_user(row, side):
    """One compact user message. The abstract is cut to 2200 characters (about 900 tokens of Russian)."""
    ab = (side.get("abstract") or "").strip()[:2200]
    lines = [f"Document type: {KIND_NOTE.get(row['doc_type'], row['doc_type'])}", f"Year: {row['year'] or 'unknown'}"]
    if row["authors"]:
        lines.append(f"Authors: {row['authors'][:150]}")
    src = row["journal"] or row["institution"]
    if src:
        lines.append(f"Journal / institution: {src[:150]}")
    if row["specialty"]:
        lines.append(f"Specialty: {row['specialty'][:120]}")
    if side.get("route"):
        lines.append(f"Catalogue topic: {side['route'][:150]}")
    lines.append(f"Title: {row['title'][:400]}")
    lines.append(f"Text available: {ab if ab else '(title only)'}")
    return "\n".join(lines)


def parse(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    sd = str(j.get("sample_data", "")).lower()
    fam = j.get("families", [])
    return {"sample_data": sd if sd in ("yes", "likely", "no") else "parse_error",
            "families": [f for f in fam if f in FAMILIES] if isinstance(fam, list) else [],
            "region": str(j.get("region", ""))[:80], "reason": str(j.get("reason", ""))[:160]}


def candidates(tiers, inv=INV, sidefile=SIDE, out=OUT):
    rows = C.read_csv(inv)
    side = {s["id"]: s for s in C.read_jsonl(sidefile)}
    done = set()
    if Path(out).exists():
        for j in C.read_jsonl(out):
            done.add(j.get("id"))
    todo = [(r, side.get(r["id"], {})) for r in rows if r["prefilter"] in tiers and r["id"] not in done]
    return todo, len(rows), len(done)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiers", default="strong,weak", help="prefilter tiers to screen (default strong,weak)")
    ap.add_argument("--limit", type=int, default=0, help="screen only the first N records (tests)")
    ap.add_argument("--dry-run", type=int, default=0, metavar="N", help="print N prompts and size statistics; no model, no output")
    ap.add_argument("--inventory", default=str(INV), help="inventory_all.csv (default harvest_grey_ru/inventory_all.csv)")
    ap.add_argument("--text", default=str(SIDE), help="inventory_text.jsonl (default harvest_grey_ru/data/inventory_text.jsonl)")
    ap.add_argument("--out", default=str(OUT), help="results file (default hpc/out/screen_ru_abstracts.jsonl)")
    ap.add_argument("--calibration", type=int, default=0, metavar="N",
                    help="write N random prefilter-passed records (stratified by channel, seed 20261013) to hpc/out/ru_calibration_sample.csv with the "
                         "model's answer (when screened) and an empty human_label column, to measure precision and recall; no model, no screening")
    args = ap.parse_args()
    out = Path(args.out)
    if args.calibration:
        import csv as _csv
        import random
        rows = [r for r in C.read_csv(args.inventory) if r["prefilter"] in ("strong", "weak")]
        side = {s["id"]: s for s in C.read_jsonl(args.text)}
        ans = {j.get("id"): j for j in C.read_jsonl(out)} if out.exists() else {}
        by = {}
        for r in rows:
            by.setdefault(r["channel"], []).append(r)
        rnd = random.Random(20261013)
        pick = []
        for ch, lst in sorted(by.items()):                      # proportional to the channel size, at least 2 per channel
            pick += rnd.sample(lst, min(len(lst), max(2, round(args.calibration * len(lst) / len(rows)))))
        pick = pick[:args.calibration] if len(pick) > args.calibration else pick
        path = PSDB / "hpc" / "out" / "ru_calibration_sample.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = _csv.writer(f, lineterminator="\n")
            w.writerow(["id", "channel", "doc_type", "year", "title", "text_available", "model_answer", "model_families", "model_reason", "human_label"])
            for r in pick:
                a = ans.get(r["id"], {})
                w.writerow([r["id"], r["channel"], r["doc_type"], r["year"], r["title"], (side.get(r["id"], {}).get("abstract") or "")[:700],
                            a.get("sample_data", ""), ",".join(a.get("families", [])), a.get("reason", ""), ""])
        print(f"wrote {len(pick)} records to {path}")
        return
    todo, n_all, n_done = candidates(set(args.tiers.split(",")), args.inventory, args.text, out)
    if args.limit:
        todo = todo[:args.limit]
    print(f"inventory {n_all} rows; {n_done} already screened; {len(todo)} to screen with {MODEL}", flush=True)
    if args.dry_run:
        sizes = [len(SYSTEM) + len(build_user(r, s)) for r, s in todo]
        step = max(1, len(todo) // args.dry_run)
        for r, s in todo[::step][:args.dry_run]:
            print("-" * 70, r["id"], r["channel"], r["prefilter"], "\n" + build_user(r, s))
        if sizes:
            print(f"\nprompt characters: min {min(sizes)}, median {sorted(sizes)[len(sizes) // 2]}, max {max(sizes)}; "
                  f"estimated tokens at 2.6 characters per token: max {int(max(sizes) / 2.6)} (limit 4096)")
        return
    if not todo:
        return
    from vllm import LLM, SamplingParams        # imported here so that --dry-run and the tests run without vllm
    out.parent.mkdir(parents=True, exist_ok=True)
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=4096,
              gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sp = SamplingParams(temperature=0, max_tokens=160)
    t0, counts = time.time(), {}
    for i in range(0, len(todo), 2000):
        chunk = todo[i:i + 2000]
        prompts = [tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": build_user(r, s)}],
            tokenize=False, add_generation_prompt=True, enable_thinking=False) for r, s in chunk]
        outs = llm.generate(prompts, sp)
        with open(out, "a", encoding="utf-8") as f:
            for (r, _), o in zip(chunk, outs):
                j = parse(o.outputs[0].text)
                counts[j["sample_data"]] = counts.get(j["sample_data"], 0) + 1
                f.write(json.dumps({"doc_id": f"ru:{r['id']}", "id": r["id"], "corpus": "ru", **j}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    summary = {"model": MODEL, "screened_this_run": len(todo), "by_answer": counts, "seconds": round(time.time() - t0), "out": str(out)}
    (PSDB / "hpc" / "out" / "summary_screen_ru_abstracts.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
