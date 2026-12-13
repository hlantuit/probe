"""Short list of National Tibetan Plateau Data Center (TPDC) datasets for the authors to download by hand.

TPDC downloads need the authors' own login, so nothing is fetched here. Reads the local-model screening of the
repository-discovery candidates (hpc/out/discovery_screened.csv) and keeps the TPDC records judged to hold
sample-level permafrost data (yes first, then likely). Writes hpc/out/tpdc_shortlist.csv (UTF-8 with BOM, opens
in Excel) and prints a one-line count as its last line.
Run: python hpc/tpdc_shortlist.py
"""
import csv
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
RANK = {"yes": 0, "likely": 1}


def main():
    rows = [r for r in csv.DictReader(open(OUT / "discovery_screened.csv", encoding="utf-8"))
            if r.get("repo") == "TPDC" and (r.get("sample_data") or "").strip().lower() in RANK]
    rows.sort(key=lambda r: (RANK[r["sample_data"].strip().lower()], r.get("title", "")))
    with open(OUT / "tpdc_shortlist.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["priority", "tpdc_id", "title", "landing_page", "families", "data_format", "reason",
                    "save_files_in_folder"])
        for r in rows:
            w.writerow([r["sample_data"], r["id"], r["title"], r["url"], r.get("families", ""), r.get("data_format", ""),
                        r.get("reason", ""), "tpdc_" + r["id"]])
    n_yes = sum(r["sample_data"].strip().lower() == "yes" for r in rows)
    print("Save each dataset's files in incoming/retrieved/<save_files_in_folder>/ on the laptop, then push the folder "
          "to Albedo (scp -r incoming/retrieved albedo0:/path/to/psdb/incoming/).")
    print(f"{len(rows)} TPDC datasets with sample data ({n_yes} yes, {len(rows) - n_yes} likely)")


if __name__ == "__main__":
    main()
