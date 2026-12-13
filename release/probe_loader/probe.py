"""Read the PROBE release into pandas.

    import probe
    db = probe.Release("path/to/release")
    db.families()                                    # variable families and their sizes
    db.variables("organic_carbon")                   # codes, labels, units, definitions
    toc = db.values("total_organic_carbon")          # long table: one row per value, with the sample's place and depth
    ice = db.values("visible_ice_content")           # values read from borehole logs come with their interval's place and depth
    wide = db.wide(["total_organic_carbon", "dry_bulk_density"], bbox=(60, 75, 100, 180))   # lat_min, lat_max, lon_min, lon_max
    db.cite(toc)                                     # the sources (citation, DOI, licence) of a selection, with its values per source
    print(db.cite_text(toc, "bibtex"))               # the same as BibTeX, or "text" for a reference list to paste

Only the release files are read (Parquet where present, else CSV): no database, no network. Values are in the canonical unit of
their variable; questionable and bad values are not in the analysis layer. A value whose 'censoring' is lt/gt is a bound, and
'not_detected' has no value: filter on 'censoring' before averaging. A value read from a borehole or exposure log sits on a logged
interval (interval_id set, sample_id empty; see Release.intervals) rather than on a sample.
"""
from pathlib import Path

import pandas as pd

__all__ = ["Release"]

_PLACE = ["sample_id", "label", "site_name", "lat", "lon", "location_uncertainty_m", "depth_top_m", "depth_bottom_m", "depth_m",
          "material_type_code"]
_PLACE_IV = ["interval_id"] + _PLACE[1:]


class Release:
    def __init__(self, path):
        self.path = Path(path)
        if not (self.path / "analysis" / "samples.csv").exists() and not (self.path / "analysis" / "samples.parquet").exists():
            raise FileNotFoundError(f"no PROBE release in {self.path} (expected analysis/samples.parquet or .csv)")
        self._cache = {}

    def _read(self, name, folder="analysis"):
        key = (folder, name)
        if key not in self._cache:
            p = self.path / folder / name
            self._cache[key] = pd.read_parquet(p.with_suffix(".parquet")) if p.with_suffix(".parquet").exists() \
                else pd.read_csv(p.with_suffix(".csv"), low_memory=False)
        return self._cache[key]

    def _has(self, name, folder="analysis"):
        p = self.path / folder / name
        return p.with_suffix(".parquet").exists() or p.with_suffix(".csv").exists()

    @property
    def samples(self):
        return self._read("samples")

    @property
    def intervals(self):
        """Logged intervals of boreholes and exposures: depth, frozen state, host material, cryostructure, ice description."""
        return self._read("intervals") if self._has("intervals") else pd.DataFrame(columns=_PLACE_IV)

    def families(self):
        v = pd.read_csv(self.path / "dictionary" / "variables.csv")
        v = v[v.n_values > 0]
        return v.groupby("family").agg(variables=("code", "size"), values=("n_values", "sum")).sort_values("values", ascending=False)

    def variables(self, family=None):
        v = pd.read_csv(self.path / "dictionary" / "variables.csv")
        v = v[v.n_values > 0]
        return (v[v.family == family] if family else v).sort_values("n_values", ascending=False).reset_index(drop=True)

    def _family_of(self, codes):
        v = pd.read_csv(self.path / "dictionary" / "variables.csv")
        fam = dict(zip(v.code, v.family.fillna("other")))
        missing = [c for c in codes if c not in fam]
        if missing:
            raise KeyError(f"unknown variable code(s): {missing}; see Release.variables()")
        return {fam[c] for c in codes}

    def values(self, variables, bbox=None, depth=None, include_derived=True, with_place=True, logged=True):
        """Long table of the given variable code(s). bbox = (lat_min, lat_max, lon_min, lon_max); depth = (top_m, bottom_m) on depth_m.
        logged=False keeps only the values measured on samples, leaving out those read from borehole and exposure logs."""
        codes = [variables] if isinstance(variables, str) else list(variables)
        df = pd.concat([self._read(f) for f in self._family_of(codes)], ignore_index=True)
        df = df[df.variable_code.isin(codes)]
        if not include_derived:
            df = df[df.is_derived == 0]
        on_iv = df.sample_id.isna() & df.interval_id.notna() if "interval_id" in df else pd.Series(False, index=df.index)
        if not logged:
            df, on_iv = df[~on_iv], on_iv[~on_iv]
        if with_place or bbox or depth:
            s, iv = self.samples, self.intervals                       # permafrost_zone: releases from 2026-10-29 on
            parts = [df[~on_iv].merge(s[[c for c in _PLACE + ["permafrost_zone"] if c in s]], on="sample_id", how="left")]
            if on_iv.any():
                parts.append(df[on_iv].merge(iv[[c for c in _PLACE_IV + ["permafrost_zone"] if c in iv]], on="interval_id", how="left"))
            df = pd.concat(parts, ignore_index=True)
            df = self._clip(df, bbox, depth)
        return df.reset_index(drop=True)

    def wide(self, variables=None, bbox=None, depth=None):
        """One row per sample: the frequent variables as columns (mean of a sample's values). variables=None keeps them all."""
        w = self._read("samples_wide")
        if variables is not None:
            keep = [v for v in ([variables] if isinstance(variables, str) else variables) if v in w.columns]
            w = w[["sample_id", "lat", "lon", "location_uncertainty_m", "depth_m", "material_type_code"] + keep].dropna(subset=keep, how="all")
        return self._clip(w, bbox, depth).reset_index(drop=True)

    def cite(self, df):
        """The sources behind a selection (a values(), samples or products table): citation, DOI, licence, and how many of the
        selection's rows each source supports (n_in_selection), largest first. Cite every source you use, and PROBE itself."""
        if "source_id" in df:
            n = df.source_id.value_counts()
        else:
            n = pd.Series([s for x in df.source_ids.dropna() for s in str(x).split("|") if s]).value_counts()
        s = self._read("sources")
        s = s[s.source_id.isin(n.index)].copy()
        s["n_in_selection"] = s.source_id.map(n).astype(int)
        return s.sort_values(["n_in_selection", "source_id"], ascending=[False, True]).reset_index(drop=True)

    def product(self, name):
        """A derived product of the release (products/): 'profiles', 'site_profiles', 'profiles_index', 'coverage_cells' or
        'coverage_zones'. Pass it to cite() for its sources."""
        return self._read(name, folder="products")

    def cite_text(self, df, fmt="text"):
        """The sources of a selection, ready to paste: fmt 'text' (one reference per line, with DOI and licence) or 'bibtex'
        (@misc entries keyed on the PROBE source id; the citation as given goes in 'note', so check authors and titles before use)."""
        s = self.cite(df)
        if fmt == "bibtex":
            out = []
            for r in s.itertuples():
                key = "".join(ch if ch.isalnum() else "_" for ch in r.source_id)
                f = [f"  note = {{{r.citation}}}"]
                if isinstance(r.doi, str) and r.doi:
                    f.append(f"  doi = {{{r.doi}}}")
                if pd.notna(r.year):
                    f.append(f"  year = {{{int(r.year)}}}")
                out.append(f"@misc{{{key},\n" + ",\n".join(f) + "\n}")
            return "\n\n".join(out)
        lines = []
        for r in s.itertuples():
            doi = f" https://doi.org/{r.doi}" if isinstance(r.doi, str) and r.doi and not r.doi.startswith("http") else (f" {r.doi}" if isinstance(r.doi, str) and r.doi else "")
            lic = f" [licence: {r.licence_code}]" if isinstance(r.licence_code, str) and r.licence_code else ""
            lines.append(f"{r.citation}{doi}{lic}")
        return f"Data from {len(s)} sources compiled in PROBE:\n" + "\n".join(lines)

    @staticmethod
    def _clip(df, bbox, depth):
        if bbox:
            la0, la1, lo0, lo1 = bbox
            df = df[df.lat.between(la0, la1) & df.lon.between(lo0, lo1)]
        if depth:
            df = df[df.depth_m.between(*depth)]
        return df
