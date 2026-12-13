"""Screen full texts with the local LLM (vLLM in the container): does the document hold SAMPLE-LEVEL tables?

Input: every .txt under the folders named in SCREEN_DIRS (default: $DATA/text/lit:$DATA/text/ru). The prompt carries the
opening pages plus every line that looks like a table caption or a sample/borehole/core mention, with page
numbers, so the model sees the tables without reading whole papers. For long reports the cue lines are thinned evenly over the
whole document (captions first), so appendix tables are seen too. The AWI report series is the folder $DATA/text/bzpm (doc_id bzpm:<volume>).
The Russian grey literature is $DATA/text/ru (doc_id ru:<inventory id>, see hpc/ru_inventory.py): CUE and CAPTION also know the
Russian words (таблица, приложение, образец, скважина, керн, разрез ...) and the system prompt gets SYSTEM_RU_NOTE for that corpus only.
Output: $PSDB/hpc/out/screen_fulltext.jsonl (doc_id, corpus, has_sample_tables, where, families, sites,
n_samples_approx, reason). Resumable. Checked against Claude's labels on a sample before use.
"""
import json
import os
import re
import time
from pathlib import Path

from vllm import LLM, SamplingParams

PSDB, DATA = Path(os.environ["PSDB"]), Path(os.environ["DATA"])
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
DIRS = [Path(d) for d in os.environ.get("SCREEN_DIRS", str(DATA / "text" / "lit") + ":" + str(DATA / "text" / "ru")).split(":")]
OUT = PSDB / "hpc" / "out" / "screen_fulltext.jsonl"
CUE = re.compile(r"^\s*(table|tab\.|таблица|табл\.|supplementary table|appendix|приложение|прил\.)\s*[\dA-ZА-ЯЁ]|"
                 r"\b(samples?|boreholes?|cores?|ice wedges?|massive ice|δ18O|d18O|TOC|ice content|radiocarbon|"
                 r"образц\w*|проб[аыуе]|скважин\w*|керн\w*|шурф\w*|разрез\w*|обнажени\w*|льдистост\w*|влажност\w*|"
                 r"радиоуглерод\w*|изотоп\w*|гранулометр\w*|засолен\w*|пыльц\w*|повторно-жильн\w*|[дδ]18[OО])", re.I)
FAMILIES = ["ice_content", "isotopes", "chemistry", "carbon", "grain_size", "ages", "pollen", "microbiology",
            "gas", "contaminants", "geotechnical", "thermal"]
SYSTEM = (
    "You screen documents for a database of permafrost SAMPLES. A document qualifies when it contains a TABLE "
    "(main text, appendix or supplement) giving values for individual samples or depth intervals of permafrost "
    "or the active layer: sediment, peat, ground ice, pore water or meltwater, gas, from cores, boreholes or "
    "exposures. Site means, maps, models and plots alone do NOT qualify. Reply with JSON only: "
    '{"has_sample_tables": "yes|likely|no", "where": "table labels and pages", "families": [...], '
    '"sites": "names", "n_samples_approx": number or null, "reason": "at most 15 words"}. families from: '
    + ", ".join(FAMILIES) + "."
)
# Added only for the Russian corpus (corpus label 'ru'): the other corpora keep the prompt they were screened with.
SYSTEM_RU_NOTE = (
    " The document below is Russian (a thesis, thesis summary, article, book or report; a few are English translations; scanned documents carry OCR noise). "
    "Таблица = table, Приложение = appendix, образец / проба = sample, скважина = borehole, керн = core, разрез / обнажение = "
    "section / exposure, шурф = pit, льдистость / влажность = ice / moisture content, засоленность = salinity, "
    "гранулометрический состав = grain size, радиоуглеродный возраст = radiocarbon age, изотопный состав = isotope composition. "
    "A table of values per sample, depth or point counts even when its headings are Russian; a table of regional means, "
    "a list of references or the table of contents does not. Give 'where' as the table labels with page numbers, 'sites' as "
    "place names in the original spelling, and 'reason' in English."
)


CAPTION = re.compile(r"^\s*(table|tab\.|tabelle|таблица|табл\.|supplementary table|appendix|annex|anhang|приложение|прил\.)\s*[\dA-ZА-ЯЁ]", re.I)


def _even(lines, budget):
    """Lines spread evenly over the whole list so that they fit into `budget` characters (all of them if they fit)."""
    if sum(len(x) + 1 for x in lines) <= budget:
        return list(range(len(lines)))
    avg = sum(len(x) + 1 for x in lines) / max(len(lines), 1)
    n = max(1, int(budget / avg))
    step = len(lines) / n
    return sorted({int(k * step) for k in range(n)})


def digest(text, limit=9000):
    """Opening pages + table captions and sample mentions with page numbers. A long report (BzPM volumes, theses) no longer
    loses its appendices: when the cue lines exceed the budget, captions get 60 % of it and both groups are thinned evenly over
    the whole document instead of being cut off after the first pages."""
    pages = text.split("\f")
    head = "\n".join(pages[:2])[:3500]
    cues = []
    for i, p in enumerate(pages, 1):
        for line in p.splitlines():
            if CUE.search(line) and len(line.strip()) > 8:
                cues.append(f"[p{i}] {line.strip()[:200]}")
    budget = limit - len(head)
    if sum(len(x) + 1 for x in cues) <= budget:
        body = "\n".join(cues)
    else:
        caps = [k for k, x in enumerate(cues) if CAPTION.search(x.split("] ", 1)[-1])]
        rest = [k for k in range(len(cues)) if k not in set(caps)]
        cap_budget = int(budget * 0.6)
        keep = [caps[j] for j in _even([cues[k] for k in caps], cap_budget)] if caps else []
        used = sum(len(cues[k]) + 1 for k in keep)
        keep += [rest[j] for j in _even([cues[k] for k in rest], max(budget - used, 0))] if rest else []
        body = "\n".join(cues[k] for k in sorted(keep))[:budget]
    return f"OPENING PAGES:\n{head}\n\nTABLE CAPTIONS AND SAMPLE MENTIONS (page numbers in brackets):\n{body}"


def parse(txt):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    h = str(j.get("has_sample_tables", "")).lower()
    fam = j.get("families", [])
    return {"has_sample_tables": h if h in ("yes", "likely", "no") else "parse_error",
            "where": str(j.get("where", ""))[:200], "families": [f for f in fam if f in FAMILIES] if isinstance(fam, list) else [],
            "sites": str(j.get("sites", ""))[:200], "n_samples_approx": j.get("n_samples_approx"),
            "reason": str(j.get("reason", ""))[:160]}


def main():
    done = {json.loads(l)["doc_id"] for l in open(OUT, encoding="utf-8")} if OUT.exists() else set()
    label = lambda d: d.parent.name if d.name == "text" else d.name   # lit | harvest_icop | harvest_ipa_reports | bzpm  (doc_id = <label>:<file stem>, e.g. bzpm:0148)
    docs = [(label(d), f) for d in DIRS if d.exists() for f in sorted(d.rglob("*.txt"))
            if f"{label(d)}:{f.stem}" not in done]
    print(f"{len(docs)} documents to screen with {MODEL}", flush=True)
    if not docs:
        return
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=12288,
              gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sp = SamplingParams(temperature=0, max_tokens=220)
    t0, counts = time.time(), {}
    for i in range(0, len(docs), 500):
        chunk = docs[i:i + 500]
        prompts = [tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM + SYSTEM_RU_NOTE if corpus == "ru" else SYSTEM},
             {"role": "user", "content": digest(f.read_text(encoding="utf-8", errors="replace"))}],
            tokenize=False, add_generation_prompt=True, enable_thinking=False) for corpus, f in chunk]
        outs = llm.generate(prompts, sp)
        with open(OUT, "a", encoding="utf-8") as fo:
            for (corpus, f), o in zip(chunk, outs):
                j = parse(o.outputs[0].text)
                counts[j["has_sample_tables"]] = counts.get(j["has_sample_tables"], 0) + 1
                fo.write(json.dumps({"doc_id": f"{corpus}:{f.stem}", "corpus": corpus, **j}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    summary = {"model": MODEL, "screened_this_run": len(docs), "by_answer": counts, "seconds": round(time.time() - t0)}
    (PSDB / "hpc" / "out" / "summary_screen_fulltext.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
