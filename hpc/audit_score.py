"""Score the human audit: every helper's answers in PROBE_answers_<name>.csv against audit_key.csv.

Per helper: planted errors caught (check items), and the share of real items flagged (wrong_variable, value_differs, wrong_unit)
among those the helper could judge (cant_tell left out), for paper values (kind A) and repository mappings (kind B), with
Wilson 95 % intervals. Between helpers: agreement on the shared items (same key), raw and Cohen's kappa on flagged/not flagged.
Pooled: every distinct real item judged by at least one helper, flagged if any helper flagged it (an upper bound until adjudicated).
Writes audit_scores.json, adjudication.csv (every item flagged by anyone or answered differently,
with what PROBE holds and what was shown; the authors fills 'verdict'), and the audit block of paper/manual_numbers.json.
Run: python hpc/audit_score.py
Round 4 (Sophia, Suzann; key column 'person'): python hpc/audit_score.py --dir audit_r4 --key audit_key_r4.csv --block audit_r4
"""
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "outgoing" / "audit"
KEY, BLOCK = "audit_key.csv", "audit"
FLAG = {"wrong_variable", "value_differs", "wrong_unit"}


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 2
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return 100 * (c - h), 100 * (c + h)


def kappa(pairs):
    n = len(pairs)
    if not n:
        return float("nan"), float("nan")
    agree = sum(a == b for a, b in pairs) / n
    pa = sum(a for a, _ in pairs) / n
    pb = sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 100 * agree, (agree - pe) / (1 - pe) if pe < 1 else float("nan")


VERDICTS = ["PROBE correct (checker mistaken)", "PROBE wrong: fix the source mapping", "PROBE wrong: fix this value",
            "cannot be decided"]


def write_xlsx(path, rows):
    """The adjudication sheet: one row per item, a dropdown for the verdict, item ids to look up in PROBE_check_<name>.html."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "adjudication"
    if not rows:
        wb.save(path)
        return
    head = list(rows[0].keys())
    ws.append(head)
    for r in rows:
        ws.append([r[h] for h in head])
    dv = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    vc = head.index("verdict") + 1
    col = ws.cell(row=1, column=vc).column_letter
    dv.add(f"{col}2:{col}{len(rows) + 1}")
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        row[vc - 1].fill = PatternFill("solid", fgColor="FFF4C2")
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    widths = {"kind": 6, "key": 48, "items": 14, "value_in_probe": 16, "value_shown": 16, "variable_shown": 28, "verdict": 34,
              "pi_note": 40}
    for i, h in enumerate(head, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = widths.get(h, 16)
    ws.freeze_panes = "C2"
    wb.save(path)


def main():
    global A, KEY, BLOCK
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="audit folder (default outgoing/audit); answers in <dir>/answers/PROBE_answers_<name>.csv")
    ap.add_argument("--key", default=KEY)
    ap.add_argument("--block", default=BLOCK, help="block of paper/manual_numbers.json to fill (round 4: audit_r4)")
    a = ap.parse_args()
    if a.dir:
        A = ROOT / a.dir
    KEY, BLOCK = a.key, a.block
    key = {r["item"]: r for r in csv.DictReader(open(A / KEY, encoding="utf-8-sig"))}
    for r in key.values():                      # the round-4 key names the helper 'person'
        r.setdefault("helper", r.get("person", ""))
    ans = {}
    for f in sorted((A / "answers").glob("PROBE_answers_*.csv")):
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if r["item"] in key and (r.get("answer") or "").strip():      # (2026-10-29) a blank row was not answered: not judged
                ans[r["item"]] = r
    helpers = sorted({key[i]["helper"] for i in ans})
    out = {"helpers": helpers, "per_helper": {}}
    by_key = defaultdict(dict)                 # real item key -> helper -> answer
    for h in helpers:
        items = [i for i, k in key.items() if k["helper"] == h and i in ans]
        chk = [i for i in items if key[i]["check_item"] == "1"]
        caught = sum(1 for i in chk if ans[i]["answer"] in FLAG)
        res = {"answered": len(items), "planted_caught": caught, "planted_total": len(chk)}
        for kind in ("A", "B"):
            real = [i for i in items if key[i]["check_item"] == "0" and key[i]["kind"] == kind]
            judged = [i for i in real if ans[i]["answer"] != "cant_tell"]
            fl = [i for i in judged if ans[i]["answer"] in FLAG]
            lo, hi = wilson(len(fl), len(judged))
            res[kind] = {"items": len(real), "judged": len(judged), "flagged": len(fl),
                         "rate": round(100 * len(fl) / len(judged), 1) if judged else None, "ci": [round(lo, 1), round(hi, 1)]}
            for i in real:
                by_key[(kind, key[i]["key"])][h] = (i, ans[i]["answer"], ans[i].get("note", ""))
        out["per_helper"][h] = res
    # agreement on items both helpers saw
    pairs = {"A": [], "B": []}
    for (kind, k), d in by_key.items():
        if len(d) == 2:
            a, b = (d[h][1] for h in helpers)
            if "cant_tell" in (a, b):
                continue
            pairs[kind].append((a in FLAG, b in FLAG))
    out["agreement"] = {kind: dict(zip(("percent", "kappa"), [round(v, 2) for v in kappa(p)]), n=len(p))
                        for kind, p in pairs.items()}
    # pooled upper bound: a real item flagged by anyone
    pooled = {}
    for kind in ("A", "B"):
        items = [(k, d) for (kd, k), d in by_key.items() if kd == kind and any(v[1] != "cant_tell" for v in d.values())]
        fl = sum(1 for _, d in items if any(v[1] in FLAG for v in d.values()))
        lo, hi = wilson(fl, len(items))
        pooled[kind] = {"judged": len(items), "flagged_by_any": fl, "rate": round(100 * fl / len(items), 1) if items else None,
                        "ci": [round(lo, 1), round(hi, 1)]}
    out["pooled_upper_bound"] = pooled
    json.dump(out, open(A / "audit_scores.json", "w", encoding="utf-8"), indent=1)

    # adjudication list
    adj = A / "adjudication.csv"
    xl = A / "adjudication.xlsx"
    old = {}
    if xl.exists():                            # the authors' verdicts live in the xlsx (dropdown); the csv is a plain copy
        from openpyxl import load_workbook
        ws = load_workbook(xl).active
        head = [c.value for c in ws[1]]
        for row in ws.iter_rows(min_row=2, values_only=True):
            r = dict(zip(head, row))
            if r.get("key"):
                old[(r["kind"], r["key"])] = (r.get("verdict") or "", r.get("pi_note") or "")
    elif adj.exists():
        for r in csv.DictReader(open(adj, encoding="utf-8-sig")):
            old[(r["kind"], r["key"])] = (r.get("verdict", ""), r.get("pi_note", ""))
    rows = []
    for (kind, k), d in sorted(by_key.items()):
        answers = {h: v[1] for h, v in d.items()}
        if not (any(a in FLAG for a in answers.values()) or len(set(answers.values())) > 1):
            continue
        i0 = next(iter(d.values()))[0]
        kr = key[i0]
        v, note = old.get((kind, k), ("", ""))
        rows.append({"kind": kind, "key": k, "items": " ".join(v[0] for v in d.values()),
                     **{f"answer_{h}": answers.get(h, "") for h in helpers},
                     **{f"note_{h}": d[h][2] if h in d else "" for h in helpers},
                     "value_in_probe": kr["value_in_probe"], "value_shown": kr["value_shown"],
                     "variable_shown": kr["variable_shown"], "verdict": v, "pi_note": note})
    with open(adj, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["kind", "key"])
        w.writeheader()
        w.writerows(rows)
    write_xlsx(xl, rows)

    # the paper's audit block: per-helper numbers summed, pooled upper bound, agreement
    man_p = ROOT / "paper" / "manual_numbers.json"
    man = json.load(open(man_p, encoding="utf-8"))
    au = man.setdefault(BLOCK, {})
    ph = out["per_helper"].values()
    au["helpers_scored"] = len(helpers)
    au["planted_caught"] = sum(r["planted_caught"] for r in ph)
    au["planted_total"] = sum(r["planted_total"] for r in ph)
    for kind, name in (("A", "paper_values"), ("B", "mappings")):
        au[f"{name}_checked"] = pooled[kind]["judged"]
        au[f"{name}_flagged"] = pooled[kind]["flagged_by_any"]
        au[f"{name}_rate"] = pooled[kind]["rate"]
        au[f"{name}_ci"] = f"{pooled[kind]['ci'][0]}–{pooled[kind]['ci'][1]}"
        au[f"{name}_kappa"] = out["agreement"][kind]["kappa"]
        au[f"{name}_agree_pct"] = out["agreement"][kind]["percent"]
        au[f"{name}_shared"] = out["agreement"][kind]["n"]
    au["adjudication_items"] = len(rows)
    au["adjudicated"] = sum(1 for r in rows if r["verdict"])
    json.dump(man, open(man_p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(json.dumps(out, indent=1))
    print(f"adjudication.csv: {len(rows)} items ({au['adjudicated']} with a verdict)")


if __name__ == "__main__":
    main()
