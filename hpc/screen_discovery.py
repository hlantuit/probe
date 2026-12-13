"""Screen the discovery candidates (and the BzPM volume titles) with the local LLM (vLLM inside the container, same
setup as hpc/screen_abstracts.py: Qwen3-32B, tensor parallel 2, gpu_memory_utilization 0.82, enforce_eager).

  --task all (default) runs both tasks below with ONE model load (a task whose input file does not exist is skipped)
  --task discovery             hpc/out/discovery_candidates.csv  ->  hpc/out/discovery_screen.jsonl (resumable, appended per chunk)
                               ->  hpc/out/discovery_screened.csv  (the 13 candidate columns + sample_data, families, data_format,
                               reason, model, screened_utc)
  --task bzpm                  hpc/out/bzpm_volumes.csv  ->  hpc/out/bzpm_screen.jsonl  (volume, relevant yes|likely|no, reason);
                               hpc/harvest_bzpm.py select merges it with the lexical selection

Resumable: records already in the .jsonl are skipped. Standard library + vllm only (no pandas): runs inside the vLLM container.
Checked against hand labels before anyone relies on it, like the other screening jobs.
Test without a GPU:  python screen_discovery.py --fake   (lexical stand-in, writes model='fake-lexical'; for pipeline tests only)
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

csv.field_size_limit(2 ** 31 - 1)

PSDB = Path(os.environ.get("PSDB") or Path(__file__).resolve().parent.parent)
DATA = Path(os.environ.get("DATA") or (PSDB / ".psdb_data"))
OUT = Path(os.environ.get("PSDB_OUT") or (PSDB / "hpc" / "out"))
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))

FAMILIES = ["ice_content", "isotopes", "chemistry", "carbon", "grain_size", "ages", "pollen", "microbiology", "gas",
            "contaminants", "geotechnical", "thermal"]
FORMATS = ["tabular", "spatial", "netcdf", "sequence", "database", "document", "images", "model_output", "unknown"]
CAND_FIELDS = ["repo", "id", "doi", "title", "url", "region", "bbox", "formats", "licence", "access", "n_files", "keywords", "abstract"]
SCREEN_FIELDS = ["sample_data", "families", "data_format", "reason", "model", "screened_utc"]

SYSTEM_DISCOVERY = (
    "You screen catalogue records of research data sets for a database of permafrost SAMPLES. A record qualifies when the data "
    "are measurements or descriptions of individual physical samples or depth intervals of permafrost or of the active layer "
    "above it: frozen or thawed sediment, soil, peat, ground ice (wedge, massive, segregated, pore ice), pore water or "
    "meltwater, trapped gas, bedrock, taken from cores, boreholes, soil pits or exposures. Sample-level chemistry, isotopes, "
    "ages, grain size, ice content, geotechnical tests, DNA or microbial data on such material all count. Maps, models, remote "
    "sensing, ground or air temperature series only, weather, glaciers, sea ice, marine or lake water, vegetation or animal "
    "surveys, and site averages alone do NOT qualify. "
    'Reply with JSON only: {"sample_data": "yes|likely|no", "families": [...], "data_format": "...", "reason": "at most 15 words"}. '
    "sample_data: yes = the description states sample-level measurements on permafrost or active-layer material; likely = "
    "probably, but not explicit; no = otherwise. families from: " + ", ".join(FAMILIES) + ". data_format from: "
    + ", ".join(FORMATS) + " (tabular = csv / excel / text tables; spatial = GIS, raster, shapefile; sequence = DNA reads)."
)

SYSTEM_BZPM = (
    "You select volumes of the series 'Berichte zur Polar- und Meeresforschung' (Reports on Polar and Marine Research, Alfred "
    "Wegener Institute) that may contain sample-level data of terrestrial or coastal PERMAFROST: field expedition reports and "
    "theses on Arctic or sub-Arctic land, coasts and shelves with permafrost, ground ice, active layer, cryolithology, "
    "periglacial processes, thermokarst, coastal erosion, Siberian, Alaskan, Canadian or Svalbard permafrost sites, with sample "
    "lists, core or borehole descriptions or laboratory tables (grain size, ice content, isotopes, carbon, ages, pollen). "
    "Marine biology, oceanography, sea ice, atmosphere, glaciers and ice cores, Antarctic ocean and geophysics volumes do NOT "
    'qualify. Reply with JSON only: {"relevant": "yes|likely|no", "reason": "at most 15 words"}.'
)


def parse(txt, task):
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        j = {}
    if task == "bzpm":
        v = str(j.get("relevant", "")).lower()
        return {"relevant": v if v in ("yes", "likely", "no") else "parse_error", "reason": str(j.get("reason", ""))[:160]}
    sd = str(j.get("sample_data", "")).lower()
    fam = j.get("families", [])
    if isinstance(fam, str):
        fam = [x.strip() for x in re.split(r"[,;|]", fam)]
    fmt = str(j.get("data_format", "")).lower().strip()
    for syn, canon in (("excel", "tabular"), ("csv", "tabular"), ("xls", "tabular"), ("table", "tabular"), ("text", "tabular"),
                       ("shape", "spatial"), ("raster", "spatial"), ("gis", "spatial"), ("geotiff", "spatial"), ("netcdf", "netcdf"),
                       ("fastq", "sequence"), ("sra", "sequence"), ("read", "sequence"), ("pdf", "document"), ("report", "document"),
                       ("image", "images"), ("photo", "images"), ("model", "model_output")):
        if fmt not in FORMATS and syn in fmt:
            fmt = canon
            break
    return {"sample_data": sd if sd in ("yes", "likely", "no") else "parse_error",
            "families": [f for f in fam if f in FAMILIES] if isinstance(fam, list) else [],
            "data_format": fmt if fmt in FORMATS else "unknown", "reason": str(j.get("reason", ""))[:160]}


def fake(rec, task):
    """Lexical stand-in for tests without a GPU."""
    t = " ".join(str(v) for v in rec.values()).lower()
    hit = re.search(r"permafrost|ground ice|ice wedge|active layer|thaw|periglacial|cryo|frozen", t)
    if task == "bzpm":
        return {"relevant": "likely" if hit else "no", "reason": "fake lexical"}
    return {"sample_data": "likely" if hit else "no", "families": [], "data_format": "unknown", "reason": "fake lexical"}


def user_prompt(rec, task):
    if task == "bzpm":
        return (f"Title: {rec.get('title', '')}\nYear: {rec.get('year', '')}\nAuthors: {rec.get('authors', '')[:200]}\n"
                f"Report type: {rec.get('report_type', '')}\nInstitution: {rec.get('institution', '')}\n"
                f"AWI division: {rec.get('divisions', '')}\nCampaign / platform: {rec.get('campaigns', '')}\n"
                f"Pages: {rec.get('pages', '')}\nAbstract: {(rec.get('abstract') or '(none)')[:2000]}")
    return (f"Repository: {rec.get('repo', '')}\nTitle: {rec.get('title', '')}\nRegion: {rec.get('region', '')}\n"
            f"Keywords: {rec.get('keywords', '')[:400]}\nFile formats listed: {rec.get('formats', '') or 'unknown'}\n"
            f"Access: {rec.get('access', '')}\nAbstract: {(rec.get('abstract') or '(none)')[:2500]}")


def read_rows(p):
    with open(p, newline="", encoding="utf-8-sig", errors="replace") as f:
        return list(csv.DictReader(f))


class Engine:
    """The vLLM engine is built once and shared by the tasks of one run (loading Qwen3-32B takes minutes)."""

    def __init__(self, fake):
        self.fake, self.llm, self.tok, self.sp = fake, None, None, None

    def ensure(self):
        if self.fake or self.llm is not None:
            return
        from vllm import LLM, SamplingParams                      # imported late so that --fake needs no vllm
        self.llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=4096,
                       gpu_memory_utilization=0.82, enforce_eager=True)
        self.tok = self.llm.get_tokenizer()
        self.sp = SamplingParams(temperature=0, max_tokens=200)

    def run(self, chunk, system, task):
        if self.fake:
            return [fake(r, task) for r in chunk]
        self.ensure()
        prompts = [self.tok.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": user_prompt(r, task)}],
            tokenize=False, add_generation_prompt=True, enable_thinking=False) for r in chunk]
        return [parse(o.outputs[0].text, task) for o in self.llm.generate(prompts, self.sp)]


def run_task(task, a, out, engine):
    if task == "discovery":
        src, jl = out / "discovery_candidates.csv", out / "discovery_screen.jsonl"
        key = lambda r: f"{r['repo']}|{r['id']}"
        system = SYSTEM_DISCOVERY
    else:
        src, jl = out / "bzpm_volumes.csv", out / "bzpm_screen.jsonl"
        key = lambda r: r["volume"]
        system = SYSTEM_BZPM
    if not src.exists():
        print(f"[{task}] {src} not found: task skipped", flush=True)
        return
    rows = read_rows(src)
    done = {}
    if jl.exists():
        for line in open(jl, encoding="utf-8"):
            if line.strip():
                j = json.loads(line)
                done[j["key"]] = j
    todo = [r for r in rows if key(r) not in done and (r.get("title") or r.get("abstract"))]
    if a.limit:
        todo = todo[: a.limit]
    print(f"[{task}] {len(rows)} records, {len(done)} already screened, {len(todo)} to screen with "
          f"{'fake-lexical' if a.fake else MODEL}", flush=True)
    t0, counts = time.time(), {}
    model_name = "fake-lexical" if a.fake else os.path.basename(MODEL.rstrip("/"))
    for i in range(0, len(todo), a.chunk):
        chunk = todo[i:i + a.chunk]
        res = engine.run(chunk, system, task)
        with open(jl, "a", encoding="utf-8") as f:
            for r, j in zip(chunk, res):
                j = dict(j, key=key(r), model=model_name, screened_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                done[j["key"]] = j
                f.write(json.dumps(j, ensure_ascii=False) + "\n")
                k = j.get("sample_data") or j.get("relevant")
                counts[k] = counts.get(k, 0) + 1
        print(f"[{task}] {i + len(chunk)} done, {counts}, {time.time() - t0:.0f} s", flush=True)
    if task == "discovery":
        outrows = []
        for r in rows:
            j = done.get(key(r))
            if not j:
                continue
            outrows.append({**{k: r.get(k, "") for k in CAND_FIELDS}, "sample_data": j.get("sample_data", ""),
                            "families": ";".join(j.get("families") or []), "data_format": j.get("data_format", ""),
                            "reason": j.get("reason", ""), "model": j.get("model", ""), "screened_utc": j.get("screened_utc", "")})
        tmp = out / "discovery_screened.csv.tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAND_FIELDS + SCREEN_FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(outrows)
        os.replace(tmp, out / "discovery_screened.csv")
        tally, by_repo = {}, {}
        for r in outrows:
            tally[r["sample_data"]] = tally.get(r["sample_data"], 0) + 1
            if r["sample_data"] in ("yes", "likely"):
                by_repo[r["repo"]] = by_repo.get(r["repo"], 0) + 1
        summary = {"task": task, "model": model_name, "records_in_table": len(outrows), "screened_this_run": len(todo),
                   "by_answer": tally, "yes_likely_by_repo": by_repo, "seconds": round(time.time() - t0)}
        (out / "summary_screen_discovery.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    else:
        tally = {}
        for j in done.values():
            tally[j.get("relevant")] = tally.get(j.get("relevant"), 0) + 1
        summary = {"task": task, "model": model_name, "screened_total": len(done), "screened_this_run": len(todo), "by_answer": tally,
                   "seconds": round(time.time() - t0)}
        (out / "summary_screen_bzpm_titles.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", choices=("all", "discovery", "bzpm"), default="all",
                    help="all = discovery candidates, then the BzPM volume titles (one model load); default all")
    ap.add_argument("--limit", type=int, default=0, help="screen at most N new records per task (tests)")
    ap.add_argument("--chunk", type=int, default=2000)
    ap.add_argument("--fake", action="store_true", help="no GPU: lexical stand-in, for pipeline tests only")
    ap.add_argument("--out", default="", help="output directory (default hpc/out)")
    a = ap.parse_args()
    out = Path(a.out) if a.out else OUT
    engine = Engine(a.fake)
    for task in (("discovery", "bzpm") if a.task == "all" else (a.task,)):
        run_task(task, a, out, engine)


if __name__ == "__main__":
    main()
