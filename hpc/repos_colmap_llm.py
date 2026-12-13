"""Local-LLM proposals for the table columns that the rules of hpc/repos_colmap.py could not decide (vLLM, inside the container; mirrors
hpc/screen_abstracts.py and hpc/scope_llm.py: same model, gpu_memory_utilization=0.82, enforce_eager=True, tensor parallel 2).

THE MODEL ONLY MAPS COLUMNS TO VARIABLES. It never sees more than the header, the EML definition, the unit and three example cells of a column; it
copies no value and it cannot assign a unit (the unit is the column's own, taken by code from the header or the EML) or a mass basis (a gravimetric
water content is resolved by the evidence ladder in hpc/repos_adc.py). A proposal is used by the adapter only when it passes the gate of
hpc/repos_colmap.validate_llm_why: role variable; a variable with a text-evidence rule (LLM_EVIDENCE) that the header or the EML definition matches; no veto (generic
header, depth or statistic in the header, bound / derived / extracted / adjusted value, another material in the table, ion reported as its element, age-model
output); the unit of the column fits the variable. The first full run (445 proposals passed the unit gate alone, about half were wrong) is why: of 3,007 answers
32 pass. Columns the model skipped in a long prompt are asked again in smaller prompts (rounds of 8 and 3 columns), so every column gets an answer.

Input   $PSDB/hpc/out/colmap_<repo>_prompts.jsonl   made by  python hpc/repos_adc.py prompts   (CPU)
Output  $PSDB/hpc/out/colmap_<repo>_llm.jsonl       one line per column: table, column, role, variable, reason, prompt_id, model   (resumable)
        $PSDB/hpc/out/colmap_<repo>_llm_done.txt     ids of the prompts finished
        $PSDB/hpc/out/colmap_<repo>.json             reviewable merge (python hpc/repos_colmap_llm.py --merge): per table and column the proposal,
                                                     whether it passed the gates, and why not
  python hpc/repos_colmap_llm.py --repo adc                run (needs the vLLM container and a GPU)
  python hpc/repos_colmap_llm.py --repo adc --dry-run 2    print two prompts, load nothing
  python hpc/repos_colmap_llm.py --repo adc --merge        CPU only
  python hpc/repos_colmap_llm.py --repo adc --review       CPU only: the proposals the adapter will use, grouped by variable (read this before the adapter run)
  python hpc/repos_colmap_llm.py --selftest                parser tests, no GPU
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

PSDB, DATA = Path(os.environ.get("PSDB", "/path/to/psdb")), Path(os.environ.get("DATA", "/path/to/psdb_data"))
sys.path.insert(0, str(PSDB / "hpc"))
import repos_colmap as M  # noqa: E402  (standard library only)

MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))
OUT = M.OUT

SYSTEM_HEAD = (
    "You map the columns of a data table to a closed vocabulary, for a database of permafrost SAMPLES (frozen ground, ground ice, the active layer above it: "
    "sediment, soil, peat, ice, pore water, gas). For every column answer a role and, for the role variable, exactly one variable code from the list, or null.\n"
    "Roles:\n"
    " feature: identifier of the core, borehole, pit, plot, transect or site where a sample was taken\n"
    " sample: identifier of one individual sample (lab number, container, sample name)\n"
    " lat, lon, elev: coordinates and elevation of the sampling location\n"
    " date, year: date or year of sampling\n"
    " depth_top, depth_bottom: upper and lower depth of the sample below the surface; depth: one depth value or a depth range written as text ('45-54')\n"
    " interval_depth: depth range of a layer, horizon or cryostratigraphic unit\n"
    " interval_label, interval_texture, interval_cryostructure, interval_horizon, interval_description: description of a layer, horizon or unit\n"
    " variable: a measured property of the sample material that matches one vocabulary variable\n"
    " extra: anything else: notes, flags, instrument or processing columns, masses and volumes used only for a calculation, site descriptors (vegetation, slope, thaw depth, "
    "water depth, snow), time series, species, derived columns without a matching variable\n"
    "Rules: use only codes of the list; when no code fits exactly answer extra, never the nearest code. A column is a variable only if its values are measurements of the "
    "sample material itself: measurements of air, snow, the water table, vegetation, instruments, sea water, lake or river water, or of a time series are extra. "
    "Never choose a mass basis yourself: use water_content_gravimetric_dry only if the definition says dry-mass basis, otherwise extra. The unit of the column must fit the "
    "variable; if it does not, answer extra. Copy the column names exactly as given.\n"
    'Reply with JSON only: {"columns": [{"column": "<name>", "role": "<role>", "variable": "<code or null>", "reason": "at most 12 words"}]}\n'
    "Variables (code | meaning | unit):\n")


def system_prompt():
    v = M.load_vocab()
    lines = [f"{c} | {d['label'][:60]} | {d['unit'] or '-'}" for c, d in v.items() if c not in ("ice_type", "cryostructure", "permafrost_state")]
    return SYSTEM_HEAD + "\n".join(lines)


def user_prompt(p):
    kn = "; ".join(f"{k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in p.get("known", {}).items() if v)
    cols = "\n".join(
        f'{i}. "{c["column"]}" | unit: {c.get("unit") or "none"} | definition: {c.get("definition") or "(none)"} | examples: {"; ".join(c.get("examples", [])) or "(none)"} | '
        f'{c.get("n_values", 0)} values, {c.get("numeric_share", 0):.0%} numeric' for i, c in enumerate(p["columns"], start=1))
    return (f"Package: {p['package']}\nKeywords: {p.get('keywords') or '(none)'}\nAbstract: {p.get('abstract') or '(none)'}\nTable: {p['entity']}\n"
            f"Already identified in this table: {kn or '(nothing)'}\nColumns to map:\n{cols}")


def parse(txt, columns):
    """List of {column, role, variable, reason} for the columns that were asked about (exact names); anything else is dropped."""
    wanted = {c["column"] for c in columns}
    loose = {}
    for w in wanted:                                                    # the model may trim, collapse blanks or change the case of a name: map it back to the exact header
        loose.setdefault(re.sub(r"\s+", " ", w.strip()).lower(), []).append(w)
    loose = {k: v[0] for k, v in loose.items() if len(v) == 1}          # only where that is unambiguous
    items = []
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        try:
            j = json.loads(m.group(0))
            items = j.get("columns", []) if isinstance(j, dict) else []
        except json.JSONDecodeError:
            items = []
    if not items:                                                       # salvage entry by entry
        for e in re.finditer(r"\{[^{}]*\"column\"[^{}]*\}", txt, re.S):
            try:
                items.append(json.loads(e.group(0)))
            except json.JSONDecodeError:
                continue
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        col = it.get("column")
        if col not in wanted:
            col = loose.get(re.sub(r"\s+", " ", str(col or "").strip()).lower())
        if col is None or col in seen:
            continue
        seen.add(col)
        role = str(it.get("role", "")).strip()
        var = it.get("variable")
        var = var.strip() if isinstance(var, str) and var.strip() and var.strip().lower() != "null" else None
        out.append({"column": col, "role": role if role in M.ROLES else "extra", "variable": var if role == "variable" else None, "reason": str(it.get("reason", ""))[:160]})
    return out


def selftest():
    cols = [{"column": "TOC %"}, {"column": "Notes"}]
    t = 'Sure. {"columns": [{"column": "TOC %", "role": "variable", "variable": "total_organic_carbon", "reason": "organic carbon"}, {"column": "Notes", "role": "extra", "variable": null, "reason": "note"}, {"column": "Other", "role": "extra"}]}'
    r = parse(t, cols)
    assert [(x["column"], x["role"], x["variable"]) for x in r] == [("TOC %", "variable", "total_organic_carbon"), ("Notes", "extra", None)], r
    assert parse("no json", cols) == []
    r = parse('{"columns": [{"column": "TOC %", "role": "weird", "variable": "x"}]}', cols)
    assert r[0]["role"] == "extra" and r[0]["variable"] is None
    r = parse('{"columns": [{"column": "TOC %", "role": "variable", "variable": "total_organic_carbon"} {"column": "Notes", "role": "extra"}]}', cols)   # broken json: salvage
    assert len(r) == 2, r
    r = parse('{"columns": [{"column": " toc %", "role": "variable", "variable": "total_organic_carbon"}]}', cols)       # a trimmed / lower-cased name maps back to the header
    assert r and r[0]["column"] == "TOC %", r
    assert parse('{"columns": [{"column": "toc", "role": "extra"}]}', [{"column": "TOC"}, {"column": "toc"}])[0]["column"] == "toc"      # exact names win; ambiguous ones are not guessed
    assert parse('{"columns": [{"column": "Toc", "role": "extra"}]}', [{"column": "TOC"}, {"column": "toc"}]) == []
    sp = system_prompt()
    assert "total_organic_carbon" in sp and "Roles:" in sp
    print("selftest ok", len(sp), "characters of system prompt")


def merge(repo):
    """Reviewable merge: per table and column the proposal and whether it passes the gate (and why not). Writes colmap_<repo>.json."""
    prompts, asked = {}, 0
    for line in open(OUT / f"colmap_{repo}_prompts.jsonl", encoding="utf-8"):
        p = json.loads(line)
        for c in p["columns"]:
            prompts[(p["table"], c["column"])] = {**c, "table_text": " ".join(str(p.get(k) or "") for k in ("table", "package", "keywords", "entity"))}
            asked += 1
    vocab = M.load_vocab()
    merged, n = {}, Counter()
    p = OUT / f"colmap_{repo}_llm.jsonl"
    for line in open(p, encoding="utf-8") if p.exists() else []:
        j = json.loads(line)
        c = prompts.get((j["table"], j["column"]), {})
        n["proposed"] += 1
        spec, why = M.validate_llm_why(j, {**c, "name": c.get("column") or j["column"]}, c.get("unit"), vocab)
        entry = {"proposal": {k: j.get(k) for k in ("role", "variable", "reason")}, "unit_used": c.get("unit"), "accepted": spec is not None}
        if spec:
            n["accepted"] += 1
            entry["spec"] = {k: spec.get(k) for k in ("role", "variable", "pending")}
        else:
            n["not_used:" + why[0]] += 1
            if why[0] != "extra":
                entry["why_not_used"] = why[1]
        merged.setdefault(j["table"], {})[j["column"]] = entry
    n["columns_asked"] = asked
    n["columns_without_an_answer"] = asked - n["proposed"]
    (OUT / f"colmap_{repo}.json").write_text(json.dumps({"counts": dict(n), "model": MODEL, "tables": merged}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(dict(n)))
    return dict(n)


def review(repo):
    """For the person who reviews the proposals (CPU, read-only): every proposal the adapter WILL USE, grouped by variable with header, unit, EML definition, example
    cells and the model's reason, then the reasons the others are not used (counts). Reads colmap_<repo>.json made by --merge."""
    merged = json.loads((OUT / f"colmap_{repo}.json").read_text(encoding="utf-8"))
    prompts = {}
    for line in open(OUT / f"colmap_{repo}_prompts.jsonl", encoding="utf-8"):
        p = json.loads(line)
        for c in p["columns"]:
            prompts[(p["table"], c["column"])] = c
    acc, rej = {}, Counter()
    for table, cols in merged["tables"].items():
        for col, e in cols.items():
            if e.get("accepted"):
                c = prompts.get((table, col), {})
                acc.setdefault(e["spec"]["variable"], []).append((table.split("/")[0][-16:], table.split("/")[-1][:40], col[:44], e.get("unit_used"), (c.get("definition") or "")[:80],
                                                                   " | ".join(c.get("examples", []))[:40], (e["proposal"].get("reason") or "")[:60]))
            elif e.get("why_not_used"):
                rej[e["why_not_used"][:90]] += 1
    print("model:", merged.get("model"), "| counts:", merged["counts"])
    print("\nPROPOSALS THE ADAPTER USES, by variable (package | table | column | unit | EML definition | examples | the model's reason):")
    for v, items in sorted(acc.items(), key=lambda kv: -len(kv[1])):
        print(f"## {v}: {len(items)}")
        for it in items:
            print("   ", " | ".join(str(x) for x in it))
    print("\nNOT USED (reason: count):")
    for k, n in rej.most_common(15):
        print("   ", n, k)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default="adc")
    ap.add_argument("--dry-run", type=int, default=0, metavar="N")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--review", action="store_true", help="print the proposals the adapter will use, for a person to check (needs --merge first)")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="only the first N prompts (tests)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.merge:
        return merge(a.repo)
    if a.review:
        return review(a.repo)
    pin = OUT / f"colmap_{a.repo}_prompts.jsonl"
    pout = OUT / f"colmap_{a.repo}_llm.jsonl"
    prompts = [json.loads(l) for l in open(pin, encoding="utf-8")] if pin.exists() else []
    answered = set()                                                      # (table, column) with an answer already: a rerun asks only for the rest
    if pout.exists():
        for l in open(pout, encoding="utf-8"):
            try:
                j = json.loads(l)
                answered.add((j["table"], j["column"]))
            except (json.JSONDecodeError, KeyError):
                continue

    def pending(ps, size):
        """Prompts (split to at most `size` columns) for the columns that have no answer yet."""
        out = []
        for p in ps:
            miss = [c for c in p["columns"] if (p["table"], c["column"]) not in answered]
            for i in range(0, len(miss), size):
                out.append({**p, "columns": miss[i:i + size], "id": p["id"] + (f"#{i // size}" if (len(miss) > size or size < 30) else "")})
        return out
    todo = pending(prompts, 30)
    if a.limit:
        todo = todo[:a.limit]
    if a.dry_run:
        sp = system_prompt()
        print(sp[:1500], "\n...\n")
        for p in todo[:a.dry_run]:
            print("=" * 80, "\n" + user_prompt(p))
        print(f"\n{len(todo)} prompts would be sent ({sum(len(p['columns']) for p in todo)} columns), system prompt {len(sp)} characters")
        return
    print(f"{len(todo)} prompts ({sum(len(p['columns']) for p in todo)} columns) to map with {MODEL}", flush=True)
    if not todo:
        return
    from vllm import LLM, SamplingParams                                # imported here so --dry-run, --merge and --selftest need no GPU
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=12288, gpu_memory_utilization=0.82, enforce_eager=True)
    tok = llm.get_tokenizer()
    sysmsg = system_prompt()
    t0, counts = time.time(), {"columns": 0, "variable": 0, "prompts_with_columns_missing_in_the_answer": 0}

    def run_round(items, label):
        for i in range(0, len(items), 100):
            chunk = items[i:i + 100]
            texts = [tok.apply_chat_template([{"role": "system", "content": sysmsg}, {"role": "user", "content": user_prompt(p)}], tokenize=False,
                                             add_generation_prompt=True, enable_thinking=False) for p in chunk]
            sps = [SamplingParams(temperature=0, max_tokens=min(3500, 90 * len(p["columns"]) + 250)) for p in chunk]
            outs = llm.generate(texts, sps)
            with open(pout, "a", encoding="utf-8") as f:
                for p, o in zip(chunk, outs):
                    res = parse(o.outputs[0].text, p["columns"])
                    if len(res) < len(p["columns"]):
                        counts["prompts_with_columns_missing_in_the_answer"] += 1
                    for r in res:
                        counts["columns"] += 1
                        counts["variable"] += r["role"] == "variable"
                        answered.add((p["table"], r["column"]))
                        f.write(json.dumps({"table": p["table"], "column": r["column"], "role": r["role"], "variable": r["variable"], "reason": r["reason"],
                                            "prompt_id": p["id"], "model": Path(MODEL).name}, ensure_ascii=False) + "\n")
            print(f"{label}: {i + len(chunk)} of {len(items)} prompts done, {counts}, {time.time() - t0:.0f} s", flush=True)
    run_round(todo, "round 1 (up to 30 columns per prompt)")
    for rnd, size in ((2, 8), (3, 3)):                                  # the model skips columns of long lists: ask for the missing ones in smaller prompts
        again = pending(prompts, size)
        if not again:
            break
        run_round(again, f"round {rnd} (the columns without an answer, {size} per prompt)")
    left = sum(1 for p in prompts for c in p["columns"] if (p["table"], c["column"]) not in answered)
    summary = {"model": MODEL, "prompts": len(prompts), "counts": counts, "columns_still_without_an_answer": left, "seconds": round(time.time() - t0), "out": str(pout)}
    (OUT / f"summary_colmap_{a.repo}_llm.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
