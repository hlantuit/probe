# PROBE: Permafrost Records Of Boreholes and Exposures – a Northern Hemisphere permafrost sample database

PROBE is a sample-level database of the permafrost of the Northern Hemisphere: every measured value of a sample of frozen ground,
ground ice or active layer that could be found in PANGAEA, data repositories, agency databases and the literature, with the
place, depth and material of its sample and the cell or page of its source.

This repository holds the code that builds it (the loaders of each kind of source, the corrections, the linkage of records
reported more than once, the scope check), the code of the figures, and a small Python loader for the release.

## The database in numbers

Release of 2026-11-19, permafrost scope only, counted in the analysis layer: samples and the logged intervals of borehole and
exposure logs, with their values in the canonical unit of each variable, questionable values left out. Most of the visible-ice
contents of the Canadian geotechnical logs are values of logged intervals.

| | |
|---|---|
| Samples | 222,143 |
| Logged intervals | 182,142 (10,768 values) |
| Sites with samples | 32,628 |
| Cores, boreholes, exposures and pits | 33,092 |
| Sources | 814 |
| Values | 491,628 |
| Variables | 115 |
| Samples with a depth | 207,579 |

| Family | Variables | Values | Samples |
|---|---|---|---|
| Sediment | 23 | 181,632 | 69,592 |
| Geotechnical and thermal | 12 | 123,732 | 97,112 |
| Carbon and nitrogen | 27 | 97,229 | 43,662 |
| Water chemistry and stable isotopes | 19 | 43,797 | 8,905 |
| Ground ice and cryostratigraphy | 9 | 29,073 | 16,461 |
| Ages | 12 | 6,309 | 4,734 |
| Palaeoecology | 7 | 5,871 | 987 |
| Contaminants | 2 | 3,022 | 2,916 |
| Gases | 4 | 963 | 188 |

![Sites, samples and variables of PROBE](docs/figures/fig01_overview.png)
*Sites, samples and variables of PROBE.*

![Where the records come from](docs/figures/fig04_provenance.png)
*Where the records come from.*

![How deep the samples reach](docs/figures/fig06_depth.png)
*How deep the samples reach.*

![Measured ground ice against the ground-ice maps](docs/figures/fig03_ice_maps.png)
*Measured ground ice against the ground-ice maps.*

![Organic carbon](docs/figures/fig09_carbon.png)
*Organic carbon.*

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
  - carbon and nitrogen stocks of profiles, 0-0.3 m (247 profiles) and 0-1 m
    (103);
  - ice and water contents in the 5 m below the permafrost table (937 boreholes);
  - calibrated radiocarbon ages, IntCal20 (3,389 ages);
  - stable water isotopes of ground ice, with the deuterium excess (6,878 samples);
  - a gridded summary by depth, in 1 x 2 degree cells (347 cells).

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
  sediment properties in the Northern Hemisphere permafrost region, release 2026-11, PANGAEA, https://doi.org/10.1594/PANGAEA.998943.
- Paper: Lantuit, H., Makopoulou, E., Hugelius, G., and Fritz, M.: PROBE: Permafrost Records Of Boreholes and Exposures – a Northern
  Hemisphere permafrost sample database, Earth Syst. Sci. Data Discuss., submitted.
- Code: Lantuit, H., Makopoulou, E., Hugelius, G., and Fritz, M.: PROBE code: adapters, corrections, linkage, scope check,
  figures and Python loader of the PROBE database, version 1.0, Zenodo, https://doi.org/10.5281/zenodo.25150982.
