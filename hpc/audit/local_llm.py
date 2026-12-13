"""Generic local-LLM runner for audit tasks (2026-10-27): reads a jsonl of prompts, writes a jsonl of answers; resumable.
Same container and model as hpc/scope_llm.py (vLLM, Qwen3-32B, tensor parallel 2). The tasks (C/N methods pass, review recall test)
build their prompts and read the answers with their own CPU-side scripts; this file only runs the model.
  input  jsonl: {"id", "system", "user", "max_tokens" (opt), "thinking" (opt, bool)}
  output jsonl: {"id", "text", "seconds"}
Run inside the container (hpc/jobs/local_llm.sbatch IN OUT): python hpc/audit/local_llm.py IN OUT [--max-len 20480]
"""
import argparse
import json
import os
import time
from pathlib import Path

DATA = Path(os.environ["DATA"])
MODEL = os.environ.get("SCREEN_MODEL", str(DATA / "models" / "Qwen3-32B"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--max-len", type=int, default=20480)
    ap.add_argument("--chunk", type=int, default=64)
    a = ap.parse_args()
    out = Path(a.out)
    done = {json.loads(l)["id"] for l in open(out, encoding="utf-8")} if out.exists() else set()
    tasks = [t for t in (json.loads(l) for l in open(a.inp, encoding="utf-8")) if t["id"] not in done]
    print(f"{len(tasks)} prompts to run ({len(done)} already done) with {MODEL}", flush=True)
    if not tasks:
        return
    from vllm import LLM, SamplingParams
    llm = LLM(model=MODEL, tensor_parallel_size=int(os.environ.get("TP", "2")), max_model_len=a.max_len,
              gpu_memory_utilization=0.85, enforce_eager=True)
    tok = llm.get_tokenizer()
    t0 = time.time()
    for i in range(0, len(tasks), a.chunk):
        chunk = tasks[i:i + a.chunk]
        prompts, params = [], []
        for t in chunk:
            msgs = [{"role": "system", "content": t["system"]}, {"role": "user", "content": t["user"]}]
            p = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=bool(t.get("thinking")))
            room = a.max_len - len(tok.encode(p)) - 16
            prompts.append(p)
            params.append(SamplingParams(temperature=0, max_tokens=max(64, min(int(t.get("max_tokens", 800)), room))))
        outs = llm.generate(prompts, params)
        with open(out, "a", encoding="utf-8") as f:
            for t, o in zip(chunk, outs):
                f.write(json.dumps({"id": t["id"], "text": o.outputs[0].text, "seconds": round(time.time() - t0)}, ensure_ascii=False) + "\n")
        print(f"{i + len(chunk)} of {len(tasks)} done, {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
