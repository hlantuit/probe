"""Fix-check selection after the round-6 fixes (2026-10-29): a targeted CSV (sample_id, source_id, note) for agentic_packets.py --targeted.
A few samples per fixed cluster, the literature sources restored after the 10:56 rebuild, the 8 documents that
slipped past the hold list, and a random draw from the backlog documents loaded at 12:10 (non-Elsevier only: agentic_packets.py drops
Elsevier sources anyway, and their spot checks go to people).
Run on Albedo (psdb env, read-only):  python hpc/audit/fixcheck_r7.py [--out $DATA/audit/fixcheck_r7.csv] [--seed 29]
"""
import argparse
import csv
import random
import sqlite3
from pathlib import Path

PSDB = Path("/path/to/psdb")

# (note, n, SQL returning sample_id, source_id)
OCC = "SELECT DISTINCT o.entity_id, o.source_id FROM occurrence o WHERE o.entity_kind = 'sample' AND "
CIT = "o.source_id IN (SELECT source_id FROM source WHERE citation LIKE '{}')"
CLUSTERS = [
    ("L2 GSC 85-11 Table 2.5 zero points, header rows, features", 4, OCC + "o.source_id = 'src:doi:10.4095/293531' AND (o.source_locator LIKE 'p51 %' OR o.source_locator LIKE 'p52 %')"),
    ("L2 GSC 85-11 p77/p78 ditto material, ER 83-2", 2, OCC + "o.source_id = 'src:doi:10.4095/293531' AND (o.source_locator LIKE 'p77 %' OR o.source_locator LIKE 'p78 %')"),
    ("L4 BzPM 0550 Appendix 5-3 water list", 3, OCC + "o.source_id LIKE 'src:doi:10.2312/bzpm_0550%' AND o.source_locator LIKE 'p238 %'"),
    ("L5 BzPM 0489 Mak 1xx links and Mak-Ovrag", 3, OCC + "o.source_id LIKE 'src:doi:10.2312/bzpm_0489%' AND (o.source_locator LIKE 'p144 %' OR o.source_locator LIKE 'p190 %')"),
    ("L6 Pumple 2016 depths, BH12B, p213/p214", 4, OCC + "o.source_id = 'src:doi:10.7939/r30z71716' AND (o.source_locator LIKE 'p201 %' OR o.source_locator LIKE 'p213 %' OR o.source_locator LIKE 'p214 %')"),
    ("L3/L7 Semenov 2020 Tables 2-4, ice form", 2, OCC + "o.source_id = 'src:doi:10.3390/geosciences10110450'"),
    ("L3 Vasil'chuk 2018 Akkani depths and distances", 2, OCC + CIT.format("%Akkani%")),
    ("L8 Mahony 2015 material, dated rows, cal_yr_BP", 3, OCC + "o.source_id = 'src:doi:10.7939/r34t6ff58'"),
    ("L1/L10/L11 Liebmann 2024 overrides, footnotes, texture", 2, OCC + CIT.format("%Liebmann%")),
    ("L12 Duguay K5 boreholes", 2, OCC + CIT.format("%Duguay%")),
    ("P3/P5 PANGAEA 936500 slices, 210Pb ages", 2, OCC + "o.source_id = 'src:pangaea:936500'"),
    ("P1 PANGAEA 937334 sulfate", 2, OCC + "o.source_id = 'src:pangaea:937334'"),
    ("P4 PANGAEA 842166 b2k ages", 2, OCC + "o.source_id = 'src:pangaea:842166'"),
    ("P5 PANGAEA 757270 Depth sed", 2, OCC + "o.source_id = 'src:pangaea:757270'"),
    ("P6 PANGAEA 924079 Location in the sample key", 2, OCC + "o.source_id = 'src:pangaea:924079'"),
    ("P8/P9 Opel 904084 station event, twins", 2, OCC + "o.source_id = 'src:pangaea:904084'"),
    ("P7 C-PEAT 928640 interpolated rows", 2, OCC + "o.source_id = 'src:pangaea:928640'"),
    ("P9/R06 963953 Bbg twins, extracts", 2, OCC + "o.source_id = 'src:pangaea:963953'"),
    ("R06 AWI pore-water 1:25 extracts", 2, OCC + CIT.format("Schirrmeister, Lutz; Siegert, Christine%Pore-water%")),
    ("P13 cumulative size fractions 880941", 2, OCC + "o.source_id = 'src:pangaea:880941'"),
    ("R05 Treat 863695 material (LOI/2 reverted)", 3, OCC + "o.source_id = 'src:pangaea:863695'"),
    ("R05 refined: 927975 LOI < 20.7 %", 2, OCC + "o.source_id = 'src:pangaea:927975'"),
    ("P10 907525 conductivity", 1, OCC + "o.source_id = 'src:pangaea:907525'"),
    ("R8 Yukon frozen_state from point records", 4, "SELECT s.sample_id, 'src:yukon:permafrost-geotech' FROM sample s WHERE s.frozen_state IS NOT NULL AND "
     "s.sf_id IN (SELECT sf_id FROM interval WHERE source_id = 'src:yukon:permafrost-geotech')"),
    ("R2 Ludwig 2018 YKD Phase", 2, OCC + CIT.format("%Ludwig%")),
    ("R3 Gunther 2024 plots and carbon", 2, OCC + "o.source_id LIKE 'src:adc:A2PR7MW35%'"),
    ("R4 Jago 2022 integer densities", 2, OCC + "o.source_id LIKE 'src:adc:A2XP6V496%'"),
    ("R5 Beilman MRB13 dry bulk density", 2, OCC + CIT.format("%Beilman%")),
    ("R1 Alaska soils stratigraphy material, roots", 3, OCC + CIT.format("%Kanevskiy%")),
    ("R12 PFThaw per-row points", 2, OCC + "o.source_id LIKE 'src:adc:A27M0427G%'"),
    ("R13 PermHg Schuster pairs", 2, OCC + "o.source_id = 'src:zenodo:18483492' AND o.extra_as_given LIKE '%Schuster%'"),
    ("R16 Palmtag water loss, LOI qualifier", 2, OCC + CIT.format("%Palmtag%")),
    ("restored after 10:56: Vonk 2017", 2, OCC + "o.source_id = 'src:doi:10.5194/tc-11-1879-2017'"),
    ("restored after 10:56: Tondu 2012", 2, OCC + "o.source_id = 'src:doc:lit__LIT-a347176315'"),
    ("restored after 10:56: Leins 2019", 2, OCC + "o.source_id = 'src:doc:lit__LIT-0e25d47944'"),
    ("restored after 10:56: BzPM 0802", 1, OCC + "o.source_id = 'src:doi:10.57738/bzpm_0802_2025'"),
]
SLIPPED = ["src:doi:10.55959/msu0579-9406-4-2023-63-2-44-59", "src:doi:10.5194/tc-20-5303-2026", "src:doc:lit__LIT-5f5fc11b1e",
           "src:doi:10.5194/bg-12-3009-2015", "src:doi:10.31857/s2076673422030141", "src:doi:10.25283/2223-4594-2024-2-164-176",
           "src:doc:lit__LIT-b7f0c13ff5", "src:doi:10.2312/bzpm_0642_2012"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/path/to/psdb_data/audit/fixcheck_r7.csv")
    ap.add_argument("--backlog", type=int, default=40)
    ap.add_argument("--seed", type=int, default=29)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    c = sqlite3.connect(f"file:{PSDB / 'db' / 'psdb.gpkg'}?mode=ro", uri=True)
    scope_out = {r["sample_id"] for r in csv.DictReader(open(PSDB / "hpc/out/scope_samples.csv", encoding="utf-8"))}
    rows, seen = [], set()

    def draw(note, n, pairs):
        pairs = sorted({p for p in pairs if p[0] not in seen and p[0] not in scope_out})
        got = rnd.sample(pairs, min(n, len(pairs)))
        for s, src in got:
            seen.add(s)
            rows.append({"sample_id": s, "source_id": src, "note": note})
        print(f"{note}: {len(got)} of {len(pairs)}", flush=True)

    for note, n, sql in CLUSTERS:
        draw(note, n, c.execute(sql).fetchall())
    for src in SLIPPED:
        draw(f"loaded past the hold list 10:56: {src}", 2, c.execute(OCC + "o.source_id = ?", (src,)).fetchall())
    # the backlog: the documents of the old hold list marked 'backlog' (the Elsevier ones never go to the review agents)
    hold = PSDB / "_backups" / "extract_hold_docs_20261029.txt"
    docs = [x.split()[0] for x in hold.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#") and x.endswith("backlog")]
    srcs = {r[0] for r in c.execute("SELECT source_id FROM source WHERE source_id LIKE 'src:doc:%' OR source_id LIKE 'src:doi:%'")}
    loc = {r[0]: r[1] for r in c.execute("SELECT source_id, local_copy FROM source")}
    want = {s for s in srcs if any(d.split(":", 1)[1] in (loc.get(s) or "") for d in docs)}
    pairs = c.execute(OCC + f"o.source_id IN ({','.join('?' * len(want))})", sorted(want)).fetchall() if want else []
    draw("backlog document loaded 2026-10-29", a.backlog, pairs)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["sample_id", "source_id", "note"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} targeted samples -> {a.out}")


if __name__ == "__main__":
    main()
