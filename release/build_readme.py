"""Write the README of the PROBE code repository from the release's summary.json and the paper figures (decision of the authors, 2026-10-27: a code
page with the figures and the basic numbers). Copies the figures it shows into <repo>/docs/figures.
  python release/build_readme.py SUMMARY.json [--repo release/github]
"""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIGS = [("fig01_overview", "Sites, samples and variables of PROBE"),
        ("fig04_provenance", "Where the records come from"),
        ("fig06_depth", "How deep the samples reach"),
        ("fig03_ice_maps", "Measured ground ice against the ground-ice maps"),
        ("fig09_carbon", "Organic carbon")]
FAMILY = {"organic_carbon": "Carbon and nitrogen", "cryostratigraphy": "Ground ice and cryostratigraphy", "sediment": "Sediment",
          "water_chemistry_isotopes": "Water chemistry and stable isotopes", "geochronology": "Ages", "gases": "Gases",
          "palaeoecology": "Palaeoecology", "biology": "Biology", "contaminants": "Contaminants",
          "geotechnical_thermal": "Geotechnical and thermal", "other": "Other"}


def n(x):
    return f"{x:,}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("summary")
    ap.add_argument("--repo", default=str(ROOT / "release" / "github"))
    ap.add_argument("--data-doi", default="", help="DOI of the PANGAEA deposit (empty at the reviewer-link stage)")
    ap.add_argument("--code-doi", default="", help="DOI of the Zenodo record of this repository")
    ap.add_argument("--paper-doi", default="", help="DOI of the ESSD discussion paper")
    a = ap.parse_args()
    pend = "[[PENDING]]"
    ddoi, cdoi, pdoi = (f"https://doi.org/{d}" if d else pend for d in (a.data_doi, a.code_doi, a.paper_doi))
    if not a.paper_doi:                                   # before ESSD assigns one, the README says "submitted"
        pdoi = "submitted"
    s = json.loads(Path(a.summary).read_text(encoding="utf-8"))
    repo = Path(a.repo)
    (repo / "docs" / "figures").mkdir(parents=True, exist_ok=True)
    fam = sorted(s["families"].items(), key=lambda kv: -kv[1]["values"])
    rows = "\n".join(f"| {FAMILY.get(k, k)} | {n(v['variables'])} | {n(v['values'])} | {n(v['samples'])} |" for k, v in fam)
    figs = []
    for f, cap in FIGS:
        src = ROOT / "figures" / "out" / f"{f}.png"
        if src.exists():
            shutil.copy2(src, repo / "docs" / "figures" / src.name)
            figs.append(f"![{cap}](docs/figures/{src.name})\n*{cap}.*\n")
    px = s.get("products_extra", {})
    text = f"""# PROBE: Permafrost Records Of Boreholes and Exposures – a Northern Hemisphere permafrost sample database

PROBE is a sample-level database of the permafrost of the Northern Hemisphere: every measured value of a sample of frozen ground,
ground ice or active layer that could be found in PANGAEA, data repositories, agency databases and the literature, with the
place, depth and material of its sample and the cell or page of its source.

This repository holds the code that builds it (the loaders of each kind of source, the corrections, the linkage of records
reported more than once, the scope check), the code of the figures, and a small Python loader for the release.

## The database in numbers

Release of {s['date']}, permafrost scope only, counted in the analysis layer: samples and the logged intervals of borehole and
exposure logs, with their values in the canonical unit of each variable, questionable values left out. Most of the visible-ice
contents of the Canadian geotechnical logs are values of logged intervals.

| | |
|---|---|
| Samples | {n(s['samples_in_scope'])} |
| Logged intervals | {n(s.get('intervals_in_scope', 0))} ({n(s.get('values_on_intervals', 0))} values) |
| Sites with samples | {n(s['sites'])} |
| Cores, boreholes, exposures and pits | {n(s['sampling_features'])} |
| Sources | {n(s['sources'])} |
| Values | {n(s['values'])} |
| Variables | {n(s['variables'])} |
| Samples with a depth | {n(s['samples_with_depth'])} |

| Family | Variables | Values | Samples |
|---|---|---|---|
{rows}

{chr(10).join(figs)}
## Reading the release

```python
import probe
db = probe.Release("path/to/release")
db.families()
toc = db.values("total_organic_carbon", bbox=(65, 75, 100, 180))   # lat_min, lat_max, lon_min, lon_max
db.cite(toc)                                                       # citation, DOI and licence of the sources used
print(db.cite_text(toc, "bibtex"))                                 # the same as BibTeX, or "text" for a reference list
gaps = db.product("coverage_cells")                                # 1 x 2 degree cells: permafrost area, samples, gap flag
prof = db.product("site_profiles")                                 # depth-binned medians and quartiles per site and variable
```

The release has three layers:
- **analysis/** is ready for analysis: in-scope samples and logged intervals only, canonical units, questionable values left out,
  derived values marked. It has one long table per variable family (a value sits on a sample or, when read from a log, on an
  interval of `intervals`), and a wide table of the frequent variables per sample.
- **core/** is the full database, with every value as given, its normalisation, flags and source locator.
- **products/** holds derived tables: depth-binned profiles per sampling feature and per site (0-0.3, 0.3-1, 1-2, 2-5, 5-10 and
  more than 10 m), and the coverage of the permafrost region by 1 x 2 degree cell and by permafrost zone, with the gaps. Five
  products serve validation and modelling:
  - carbon and nitrogen stocks of profiles, 0-0.3 m ({n(px.get('carbon_stocks_profiles_0_03m', 0))} profiles) and 0-1 m
    ({n(px.get('carbon_stocks_profiles_0_1m', 0))});
  - ice and water contents in the 5 m below the permafrost table ({n(px.get('ice_below_table_boreholes', 0))} boreholes);
  - calibrated radiocarbon ages, IntCal20 ({n(px.get('radiocarbon_calibrated', 0))} ages);
  - stable water isotopes of ground ice, with the deuterium excess ({n(px.get('ground_ice_isotopes_samples', 0))} samples);
  - a gridded summary by depth, in 1 x 2 degree cells ({n(px.get('gridded_cells', 0))} cells).

`dictionary/datapackage.json` describes every table and field (Frictionless Data), and `dictionary/variables.csv` defines every
variable and its unit.

## Building the database

The code of this repository rebuilds the database from the raw source files. The raw files are not part of the repository: they
are fetched from their repositories, or come from the publications cited in `analysis/sources.csv`. Full texts of papers were
obtained under institutional agreements and are not redistributed; the values taken from their tables are in the release, each
with the citation of its paper.

The scripts expect three locations, set in `hpc/common.sh`:
- `PSDB`: this repository, with the database in `db/`;
- `DATA`: the raw source files and the outputs;
- `PY`: the Python interpreter of an environment with pandas, pyarrow, geopandas, shapely and openpyxl.

In the scripts they read `/path/to/psdb`, `/path/to/psdb_data` and `/path/to/conda_envs`; replace these with your own paths. The jobs
in `hpc/jobs/` are written for a Slurm cluster. `hpc/jobs/rebuild_and_release.sbatch` runs the whole chain (the loaders of every kind
of source, the corrections, the linkage, the scope check and the counts), then writes the release, its products and the supplement
tables. Before the deposit at PANGAEA, `release/clean_deposit.py` rewrote the working labels in PROBE's own notes in plain
words (values, codes and identifiers unchanged; checked cell by cell by `release/verify_clean_deposit.py`).

## Licence

The code is released under the MIT licence (`LICENSE`). The data release is published on PANGAEA under CC BY 4.0;
`analysis/sources.csv` gives the citation and licence of every source. Cite the sources of the values you use: `db.cite()` lists them.

## Citation

- Data: Lantuit, H., Makopoulou, E., Hugelius, G., and Fritz, M.: PROBE: sample-level database of ground ice, organic carbon and
  sediment properties in the Northern Hemisphere permafrost region, release 2026-11, PANGAEA, {ddoi}.
- Paper: Lantuit, H., Makopoulou, E., Hugelius, G., and Fritz, M.: PROBE: Permafrost Records Of Boreholes and Exposures – a Northern
  Hemisphere permafrost sample database, Earth Syst. Sci. Data Discuss., {pdoi}.
- Code: Lantuit, H., Makopoulou, E., Hugelius, G., and Fritz, M.: PROBE code: adapters, corrections, linkage, scope check,
  figures and Python loader of the PROBE database, version 1.0, Zenodo, {cdoi}.
"""
    (repo / "README.md").write_text(text, encoding="utf-8")
    shutil.copy2(ROOT / "release" / "probe_loader" / "probe.py", repo / "probe.py")
    shutil.copy2(ROOT / "release" / "LICENSE", repo / "LICENSE")
    print(f"README with {len(figs)} figures -> {repo / 'README.md'}")


if __name__ == "__main__":
    main()
