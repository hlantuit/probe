"""Measure the normaliser on the real-string corpus.

    .venv/Scripts/python -m normaliser.evaluate sample   # draw the gold sample (fixed seed) -> normaliser/gold_sample.csv
    .venv/Scripts/python -m normaliser.evaluate run      # run on the whole corpus + score against normaliser/gold_labels.csv

Metrics (all computed, written to normaliser/out/):
  coverage      share of non-empty strings with >= 1 vocabulary code (confidence >= 0.6), per split / source / hint
  gold scores   on hand-labelled strings: micro precision / recall / F1 over codes, and the share of strings whose
                predicted code set equals the gold set ('exact string hit rate'), per split.
Gold labels were written by the nomenclature agent from the raw string only (normaliser output not shown while
labelling); they are a judgement, documented in gold_labels.csv (column 'note').
"""
import csv
import os
import random
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from normaliser.normaliser import Normaliser  # noqa: E402

CORPUS = os.path.join(ROOT, "raw_strings", "test_corpus.csv")
GOLD_SAMPLE = os.path.join(HERE, "gold_sample.csv")
GOLD = os.path.join(HERE, "gold_labels.csv")
OUT = os.path.join(HERE, "out")
MIN_CONF = 0.6


def load_corpus():
    with open(CORPUS, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sample(n_dev=90, n_heldout=160, seed=20261002):
    rows = load_corpus()
    rnd = random.Random(seed)
    out = []
    for split, n in (("dev", n_dev), ("heldout", n_heldout)):
        pool = [r for r in rows if r["split"] == split]
        by = defaultdict(list)
        for r in pool:
            by[(r["source"], r["field_hint"])].append(r)
        # proportional allocation with at least 2 per stratum
        keys = sorted(by)
        alloc = {k: max(2, round(n * len(by[k]) / len(pool))) for k in keys}
        for k in keys:
            out += rnd.sample(by[k], min(alloc[k], len(by[k])))
    with open(GOLD_SAMPLE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "split", "source", "column", "field_hint", "raw"])
        w.writeheader()
        for r in out:
            w.writerow({k: r[k] for k in w.fieldnames})
    return out


def score(pred, gold):
    tp = len(pred & gold)
    return tp, len(pred - gold), len(gold - pred)


def run():
    os.makedirs(OUT, exist_ok=True)
    n = Normaliser()
    rows = load_corpus()
    res_rows = []
    cov = defaultdict(Counter)
    for r in rows:
        res = n.normalise(r["raw"], r["field_hint"])
        codes = res.codes(min_conf=MIN_CONF)
        has = bool(codes)
        for key in (("split", r["split"]), ("source", r["source"]), ("hint", r["field_hint"]), ("all", "all")):
            if res.status == "empty":
                cov[key]["empty"] += 1
                continue
            cov[key]["n"] += 1
            cov[key]["with_code"] += has
            cov[key][res.status] += 1
        res_rows.append(dict(id=r["id"], split=r["split"], source=r["source"], column=r["column"], field_hint=r["field_hint"], raw=r["raw"],
                             status=res.status, codes="|".join(codes), confidences="|".join(f"{m.code}:{m.confidence}" for m in res.matches),
                             frozen_state=res.frozen_state or "", unmapped_tokens=" ".join(res.unmapped_tokens), flags=" | ".join(res.flags)))
    with open(os.path.join(OUT, "corpus_results.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(res_rows[0]))
        w.writeheader()
        w.writerows(res_rows)
    with open(os.path.join(OUT, "coverage.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "value", "n_nonempty", "n_with_code", "coverage", "mapped", "partial", "descriptor_only", "unmapped", "empty"])
        for (g, v), c in sorted(cov.items()):
            w.writerow([g, v, c["n"], c["with_code"], round(c["with_code"] / c["n"], 3) if c["n"] else "", c["mapped"], c["partial"],
                        c["descriptor_only"], c["unmapped"], c["empty"]])
    # gold
    gold_scores = {}
    if os.path.exists(GOLD):
        by_id = {r["id"]: r for r in res_rows}
        agg = defaultdict(lambda: Counter())
        detail = []
        with open(GOLD, encoding="utf-8") as f:
            for g in csv.DictReader(f):
                r = by_id.get(g["id"])
                if r is None:
                    continue
                pred = set(filter(None, r["codes"].split("|")))
                gold = set(filter(None, g["gold_codes"].split("|")))
                tp, fp, fn = score(pred, gold)
                for key in (g["split"], "all"):
                    a = agg[key]
                    a["n"] += 1; a["tp"] += tp; a["fp"] += fp; a["fn"] += fn
                    a["exact"] += pred == gold
                    a["gold_nonempty"] += bool(gold)
                    a["exact_nonempty"] += (pred == gold) and bool(gold)
                    a["true_empty"] += (not gold) and (not pred)
                    a["gold_empty"] += not gold
                detail.append(dict(id=g["id"], split=g["split"], raw=g["raw"], gold=g["gold_codes"], pred=r["codes"], tp=tp, fp=fp, fn=fn,
                                   exact=int(pred == gold), note=g.get("note", "")))
        with open(os.path.join(OUT, "gold_detail.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(detail[0]))
            w.writeheader()
            w.writerows(detail)
        with open(os.path.join(OUT, "gold_scores.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["split", "n_strings", "precision", "recall", "f1", "exact_string_hit_rate", "n_gold_nonempty", "exact_hit_rate_nonempty",
                        "n_gold_empty", "true_empty"])
            for k, a in sorted(agg.items()):
                p = a["tp"] / (a["tp"] + a["fp"]) if a["tp"] + a["fp"] else 0
                rc = a["tp"] / (a["tp"] + a["fn"]) if a["tp"] + a["fn"] else 0
                f1 = 2 * p * rc / (p + rc) if p + rc else 0
                gold_scores[k] = dict(n=a["n"], precision=round(p, 3), recall=round(rc, 3), f1=round(f1, 3), exact=round(a["exact"] / a["n"], 3),
                                      n_nonempty=a["gold_nonempty"], exact_nonempty=round(a["exact_nonempty"] / a["gold_nonempty"], 3) if a["gold_nonempty"] else "",
                                      n_empty=a["gold_empty"], true_empty=a["true_empty"])
                s = gold_scores[k]
                w.writerow([k, s["n"], s["precision"], s["recall"], s["f1"], s["exact"], s["n_nonempty"], s["exact_nonempty"], s["n_empty"], s["true_empty"]])
    return cov, gold_scores


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "sample":
        s = sample()
        print(len(s), Counter(r["split"] for r in s))
    else:
        cov, gs = run()
        for k in (("all", "all"), ("split", "dev"), ("split", "heldout")):
            c = cov[k]
            print(k, "n", c["n"], "with_code", c["with_code"], "coverage", round(c["with_code"] / c["n"], 3) if c["n"] else None)
        for k, v in gs.items():
            print("gold", k, v)
