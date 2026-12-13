"""Finish and pack a cleaned PROBE deposit (2026-12-12), after clean_deposit.py, clean_deposit_special.py and
verify_clean_deposit.py.

1. analysis checksum: sha256 over analysis/*.parquet (name + bytes, sorted), exactly as release/build_release.py computes
   it; written into every summary.json (content_sha256_analysis) and README.md (the 16-character prefix), with one line
   that records the edit of the notes.
2. supplement_tables/manifest.csv: bytes and md5 recomputed for every path it lists.
3. zips: one per layer, members in the order of the original zip, names unchanged.
4. file_summary.tsv: the original descriptions, new sizes and md5.

    python release/pack_clean_deposit.py NEW_DIR ORIG_ZIP_DIR OUT_ZIP_DIR SUPPLEMENT_DIR
"""
import csv, hashlib, io, json, os, re, sys, zipfile

NOTE = ("Text of PROBE's own notes edited on 2026-12-12 (release/clean_deposit.py: working labels replaced by plain "
        "words); values, codes and identifiers unchanged.")


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 24), b""):
            h.update(b)
    return h.hexdigest()


def analysis_sha(new):
    d = os.path.join(new, "analysis", "analysis")
    sha = hashlib.sha256()
    for f in sorted(x for x in os.listdir(d) if x.endswith(".parquet")):
        sha.update(f.encode())
        sha.update(open(os.path.join(d, f), "rb").read())
    return sha.hexdigest()


def main(new, orig_zips, out, sup):
    sha = analysis_sha(new)
    old_sha = None
    for root, _, files in os.walk(new):
        for f in files:
            p = os.path.join(root, f)
            if f == "summary.json":
                j = json.load(open(p, encoding="utf-8"))
                old_sha = j.get("content_sha256_analysis", old_sha)
                j["content_sha256_analysis"] = sha
                j["notes_edited"] = "2026-12-12"
                json.dump(j, open(p, "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=1)
    assert old_sha, "no summary.json with a checksum"
    for root, _, files in os.walk(new):
        for f in files:
            if f == "README.md":
                p = os.path.join(root, f)
                s = open(p, encoding="utf-8", newline="").read()
                if old_sha[:16] in s:
                    s = s.replace(old_sha[:16], sha[:16], 1)
                    lines = s.split("\n")
                    i = next(k for k, l in enumerate(lines) if sha[:16] in l)
                    if NOTE not in s:
                        lines.insert(i + 1, NOTE)
                    open(p, "w", encoding="utf-8", newline="").write("\n".join(lines))
    man = os.path.join(new, "supplement_tables", "manifest.csv")
    rows = list(csv.reader(open(man, encoding="utf-8", newline="")))
    for r in rows[1:]:
        for base in (os.path.join(new, "supplement_tables"), sup):
            p = os.path.join(base, r[0])
            if os.path.exists(p):
                r[1], r[2] = str(os.path.getsize(p)), md5(p)
                break
        else:
            print("manifest: not found, kept as is:", r[0])
    csv.writer(open(man, "w", encoding="utf-8", newline=""), lineterminator="\n").writerows(rows)
    os.makedirs(out, exist_ok=True)
    desc = {r["File name"]: r["Description"] for r in csv.DictReader(open(os.path.join(orig_zips, "file_summary.tsv"), encoding="utf-8"), delimiter="\t")}
    summary = [["File name", "Description", "Size (bytes)", "MD5"]]
    for z in sorted(x for x in os.listdir(orig_zips) if x.endswith(".zip")):
        layer = re.sub(r"^PROBE_\d{4}-\d{2}_|\.zip$", "", z)
        src = zipfile.ZipFile(os.path.join(orig_zips, z))
        dst = os.path.join(out, z)
        with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as w:
            for info in src.infolist():
                p = os.path.join(new, layer, info.filename)
                if info.is_dir():
                    continue
                w.write(p, info.filename)
        assert [i.filename for i in zipfile.ZipFile(dst).infolist()] == [i.filename for i in src.infolist() if not i.is_dir()]
        summary.append([z, desc[z], str(os.path.getsize(dst)), md5(dst)])
        print(z, summary[-1][2], summary[-1][3], flush=True)
    with open(os.path.join(out, "file_summary.tsv"), "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh, delimiter="\t", lineterminator="\n").writerows(summary)
    print("analysis sha256", old_sha[:16], "->", sha[:16])


if __name__ == "__main__":
    main(*sys.argv[1:5])
