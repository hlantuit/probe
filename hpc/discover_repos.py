#!/usr/bin/env python3
"""Find permafrost SAMPLE datasets that the project does not hold yet, in public catalogues (no logins, no CAPTCHA /
bot-check workarounds, polite rate limits). Runs on Albedo (CPU job), tested locally.

Stages (python hpc/discover_repos.py <stage> [options]; see hpc/jobs/discover.sbatch):

  discover    query the catalogues (hpc/discover_connectors.py), keep one JSONL of normalised hits per connector under
              $DATA/discovery/hits/, de-duplicate against what the project holds, enrich the new records, and write
                hpc/out/discovery_candidates.csv        new records, 13 columns (repo, id, doi, title, url, region, bbox, formats,
                                                         licence, access, n_files, keywords, abstract)
                hpc/out/discovery_candidates_extra.jsonl  file lists, years, authors, flags (read by the download stage)
                hpc/out/discovery_all_hits.csv           every hit incl. the ones dropped as already known / duplicate
                hpc/out/discovery_repo_status.csv        per connector: status, counts, requests, errors
  assemble    re-run only the de-duplication / enrichment / outputs from the stored hits (no new queries)
  download    for records screened yes / likely (hpc/screen_discovery.py -> discovery_screened.csv) with access = open and
              machine-readable files (CSV, TSV, tab, XLSX, XLS, ODS, zip of these): download to
              $DATA/raw/discovery/<repo>/<id>/ with a manifest (url, sha256, bytes, licence); then profile + summarize.
              Dryad files need the authors' credentials (DRYAD_TOKEN, or DRYAD_CLIENT_ID + DRYAD_CLIENT_SECRET, from the environment
              or ~/.config/psdb/tdm_keys.env; never printed): without them the Dryad records stay on discovery_for_pi.csv.
              `download --only dryad` fetches just those, after the credentials are in place (CC0, manifest rows carry it).
  profile     profile the downloaded tables (formats, column layouts, roles, clusters) -> hpc/out/discovery_formats.csv,
              discovery_layouts.csv; so that the generic adapters can be chosen. No adapter is written here.
  summarize   write hpc/out/summary_discovery.json, discovery_for_pi.csv (registration / request) and
              discovery_pdf_candidates.csv (document-only records for the text pipeline)
  list        list the connectors

Common options: --only a,b  --skip a,b  --limit N (raw hits per connector, for tests)  --out DIR  --data DIR  --refresh
Paths: PSDB / DATA from the environment (hpc/common.sh); --out overrides hpc/out, --data overrides $DATA.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urlparse
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import discovery_lib as L                                       # noqa: E402
from discovery_lib import (BotCheck, CAND_FIELDS, Holdings, Http, HttpFail, RateLimited, log)  # noqa: E402
import discover_connectors as C                                 # noqa: E402
import discover_profile as PR                                   # noqa: E402

ALL_HITS_FIELDS = CAND_FIELDS + ["known_kind", "known_in", "known_key", "strong", "also_in", "query"]
SCREEN_FIELDS = ["sample_data", "families", "data_format", "reason", "model", "screened_utc"]
MANIFEST_FIELDS = ["repo", "dataset_id", "file", "url", "retrieved_utc", "sha256", "bytes", "http_status", "licence", "note"]
STATUS_FIELDS = ["connector", "description", "status", "raw_hits", "kept", "known_held", "known_inventoried", "known_lead_kept",
                 "duplicates", "new", "requests_net", "requests_cache", "seconds", "error", "notes", "started_utc"]


# ------------------------------------------------------------------------------------------------ paths and options
def paths(a):
    out = Path(a.out) if a.out else L.OUT
    data = Path(a.data) if a.data else L.DATA
    d = {"out": out, "data": data, "hits": data / "discovery" / "hits", "cache": data / "discovery" / "cache",
         "raw": data / "raw" / "discovery", "tmp": data / "discovery" / "tmp"}
    for k in ("out", "hits", "cache", "raw", "tmp"):
        d[k].mkdir(parents=True, exist_ok=True)
    return d


def add_common(p):
    p.add_argument("--only", default="", help="comma list of connectors (see 'list'); for download: only the records of those "
                   "repositories, e.g. --only dryad")
    p.add_argument("--skip", default="", help="comma list of connectors to skip")
    p.add_argument("--limit", type=int, default=0, help="stop each connector after N raw hits (tests)")
    p.add_argument("--pdc-pages", type=int, default=0, help="PDC: read only the first N pages of 20 (tests; 0 = all)")
    p.add_argument("--max-per-query", type=int, default=0, help="cap on hits per keyword query (0 = connector default)")
    p.add_argument("--out", default="", help="output directory (default hpc/out)")
    p.add_argument("--data", default="", help="scratch directory (default $DATA)")
    p.add_argument("--refresh", action="store_true", help="ignore the on-disk response cache")
    p.add_argument("--cache-days", type=int, default=30, help="response cache age limit in days")
    p.add_argument("--max-enrich", type=int, default=6000, help="max records enriched per run (file lists, abstracts)")


def select_names(a):
    names = list(C.CONNECTORS)
    if a.only:
        want = [x.strip() for x in a.only.split(",") if x.strip()]
        bad = [w for w in want if w not in C.CONNECTORS]
        if bad:
            sys.exit(f"unknown connector(s): {bad}; known: {list(C.CONNECTORS)}")
        names = [n for n in names if n in want]
    if a.skip:
        names = [n for n in names if n not in {x.strip() for x in a.skip.split(",")}]
    return names


def read_jsonl(p):
    out = []
    if Path(p).exists():
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    return out


def write_jsonl(p, rows):
    tmp = Path(str(p) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


# ------------------------------------------------------------------------------------------------ discover
def run_connectors(a, P):
    http = Http(cache_dir=P["cache"], refresh=a.refresh, max_age_days=a.cache_days)
    ctx = None
    for name in select_names(a):
        fn, desc = C.CONNECTORS[name]
        log(f"== {name}: {desc}")
        net0, cache0 = sum(v for k, v in http.stats.items() if k.endswith(":net")), sum(v for k, v in http.stats.items() if k.endswith(":cache"))
        ctx = C.Ctx(http, a)                                             # fresh counters per connector
        raw0, notes0 = {}, {}
        t0 = time.time()
        st = {"connector": name, "description": desc, "status": "ok", "error": "", "started_utc": L.now_utc()}
        recs = []
        try:
            for rec in fn(ctx):
                recs.append(rec)
        except BotCheck as e:
            st.update(status="blocked" if not recs else "partial", error=f"bot-check, not bypassed: {e}")
        except RateLimited as e:
            st.update(status="rate_limited" if not recs else "partial", error=str(e))
        except Exception as e:                                           # a connector must never stop the others
            st.update(status="error" if not recs else "partial", error=L.short_exc(e))
        if any(v.get("blocked") for v in ctx.extra.values()) and st["status"] == "ok":
            st["status"] = "blocked" if not recs else "blocked_fallback"
        new_raw = {k: v - raw0.get(k, 0) for k, v in ctx.raw.items() if v - raw0.get(k, 0)}
        st["raw_hits"] = sum(new_raw.values())
        st["kept"] = len(recs)
        st["requests_net"] = sum(v for k, v in http.stats.items() if k.endswith(":net")) - net0
        st["requests_cache"] = sum(v for k, v in http.stats.items() if k.endswith(":cache")) - cache0
        st["seconds"] = round(time.time() - t0, 1)
        st["notes"] = " | ".join(m for k, v in ctx.notes.items() for m in v[notes0.get(k, 0):])
        st["extra"] = {k: v for k, v in ctx.extra.items() if v}
        st["raw_by_repo"] = new_raw
        hp, sp = P["hits"] / f"{name}.jsonl", P["hits"] / f"{name}.status.json"
        if recs or st["status"] == "ok" or not hp.exists():
            write_jsonl(hp, recs)
        else:
            st["notes"] += " | previous hits kept (this run failed)"
        sp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
        log(f"   -> {st['status']}: raw {st['raw_hits']}, kept {len(recs)}, net requests {st['requests_net']}, "
            f"cache {st['requests_cache']}, {st['seconds']} s" + (f", {st['error']}" if st["error"] else ""))
    return http, ctx


REPO_KEYS = {"Polar Data Catalogue": "pdc", "NWT Discovery Portal": "nwt", "Yukon open data": "yukon", "AWI APGC": "apgc",
             "TPDC": "tpdc", "Figshare": "figshare", "NCBI BioProject": "ncbi", "MEGA14C": "figshare"}


def id_keys(rec):
    keys = [f"ncbi:{a}" for a in rec.get("x_acc") or []]             # INSDC accessions seen through OmicsDI / OpenAIRE
    if rec.get("x_resource_url"):                                    # NWT: leads were reported with the document URL, not the record page
        keys.append("url:" + L.norm_url(rec["x_resource_url"]))
    k = REPO_KEYS.get(rec["repo"])
    if not k:
        return keys
    rid = rec["id"].lower() if k in ("yukon", "apgc", "tpdc", "nwt") else rec["id"]
    return keys + [f"{k}:{rid}"]


def assemble(a, P, http=None):
    """De-duplicate against the holdings, enrich the new records, write the discovery outputs."""
    if http is None:
        http = Http(cache_dir=P["cache"], refresh=False, max_age_days=a.cache_days)
    ctx = C.Ctx(http, a)
    log("loading what the project already holds")
    H = Holdings(data=P["data"], out=P["out"]).load()
    log(f"   {len(H.index)} keys from {dict(H.counts)}")
    recs, statuses = [], {}
    for name in C.CONNECTORS:
        hp, sp = P["hits"] / f"{name}.jsonl", P["hits"] / f"{name}.status.json"
        if sp.exists():
            statuses[name] = json.loads(sp.read_text(encoding="utf-8"))
        for r in read_jsonl(hp):
            r["_connector"] = name
            recs.append(r)
    log(f"{len(recs)} stored hits from {len(statuses)} connectors")

    seen, by_repo = {}, defaultdict(Counter)
    for r in recs:
        ids = id_keys(r)
        extra_text = " ".join(r.get("x_all_dois") or [])
        kw = dict(doi=r["doi"], url=r["url"], title=r["title"], ids=ids, extra_text=extra_text)
        nontitle = [k for k in Holdings.keys_for(**kw) if not k.startswith("title:")]
        if r.get("x_derived"):                    # derived tables (wiDB project, IGSN group, BioProject): own key, DOI / URL are shared
            nontitle = [f"{r['repo']}:{r['id']}"] + [k for k in ids if k.startswith("ncbi:")]
        dup = next((seen[k] for k in nontitle if k in seen), None)
        r["known_kind"], r["known_in"], r["known_key"] = "", "", ""
        if dup is not None:
            r["known_kind"], r["known_in"] = "duplicate", f"{dup['repo']}:{dup['id']}"
            dup.setdefault("x_also_in", []).append(r["repo"])
            by_repo[r["_connector"]]["duplicates"] += 1
            continue
        for k in nontitle:
            seen[k] = r
        m = H.match(**kw)
        if m:
            r["known_kind"], r["known_in"], r["known_key"] = m
        if r.get("x_force") and r["known_kind"] == "inventoried":
            r["known_kind"] = "lead"              # global database the authors asked for: the filtered subset is not held, keep it
        by_repo[r["_connector"]][{"held": "known_held", "inventoried": "known_inventoried", "lead": "known_lead_kept"}.get(r["known_kind"], "new")] += 1
    new = [r for r in recs if r["known_kind"] in ("", "lead")]
    log(f"{len(new)} new candidates (incl. {sum(1 for r in new if r['known_kind'] == 'lead')} colleague leads kept because nothing is "
        f"fetched for them); known: {Counter(r['known_kind'] for r in recs)}")

    # enrichment (file lists, abstracts) only for the new records
    todo = [r for r in new if r["repo"] in C.ENRICHERS]
    n_done = n_fail = 0
    for r in todo[: a.max_enrich]:
        try:
            C.ENRICHERS[r["repo"]](ctx, r)
            n_done += 1
        except BotCheck as e:
            ctx.note(r["repo"], f"enrichment blocked by bot-check: {e}")
            break
        except Exception as e:
            n_fail += 1
            r["x_enrich_error"] = L.short_exc(e, 120)
            if getattr(e, "status", None) in (401, 403):               # the record exists but its details are not public
                r["access"] = "request"
                r["x_access_note"] = f"record detail not accessible (HTTP {e.status}): private, embargoed or withdrawn; ask the repository"
        if n_done and n_done % 100 == 0:
            log(f"   enriched {n_done}/{len(todo)}")
    log(f"enriched {n_done} records ({n_fail} failed, {max(0, len(todo) - a.max_enrich)} left over the cap)")

    # outputs
    out = P["out"]
    for r in recs:
        r["strong"] = r.get("x_strong", "")
        r["also_in"] = ";".join(sorted(set(r.get("x_also_in") or [])))
        r["query"] = r.get("x_query", "")
    L.write_csv(out / "discovery_all_hits.csv", recs, ALL_HITS_FIELDS)
    L.write_csv(out / "discovery_candidates.csv", new, CAND_FIELDS)
    extras = []
    for r in new:
        e = {"repo": r["repo"], "id": r["id"], "known_lead": r["known_in"] if r["known_kind"] == "lead" else ""}
        e.update({k[2:]: v for k, v in r.items() if k.startswith("x_")})
        extras.append(e)
    write_jsonl(out / "discovery_candidates_extra.jsonl", extras)

    st_rows = []
    for name in C.CONNECTORS:
        st = statuses.get(name)
        if not st:
            continue
        c = by_repo.get(name, Counter())
        st_rows.append({**st, **{k: c.get(k, 0) for k in ("known_held", "known_inventoried", "known_lead_kept", "duplicates", "new")}})
    L.write_csv(out / "discovery_repo_status.csv", st_rows, STATUS_FIELDS)
    meta = {"generated_utc": L.now_utc(), "holdings_keys": len(H.index), "holdings_sources": dict(H.counts), "hits": len(recs),
            "new_candidates": len(new), "known": dict(Counter(r["known_kind"] or "new" for r in recs)),
            "enriched": n_done, "enrich_failed": n_fail, "enrich_notes": {k: v for k, v in ctx.notes.items()}}
    (out / "discovery_assemble.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    summarize(a, P)
    return new


def stage_discover(a):
    P = paths(a)
    http, ctx = run_connectors(a, P)
    assemble(a, P, http)


def stage_assemble(a):
    assemble(a, paths(a))


# ------------------------------------------------------------------------------------------------ screened table
def load_screened(P):
    sp = P["out"] / "discovery_screened.csv"
    if sp.exists():
        return L.read_csv(sp), True
    return L.read_csv(P["out"] / "discovery_candidates.csv"), False


def load_extras(P):
    return {(e["repo"], e["id"]): e for e in read_jsonl(P["out"] / "discovery_candidates_extra.jsonl")}


# ------------------------------------------------------------------------------------------------ download
def derive_igsn(rec, ex, dest_dir, http):
    rows = ex.get("igsn_rows") or []
    f = dest_dir / "igsn_samples.csv"
    L.write_csv(f, rows, ["igsn_doi", "title", "lat", "lon", "place", "year", "sample_types", "contributor", "url", "licence"])
    return [(f, "derived from the DataCite / SESAR IGSN metadata records of the group", rec.get("url", ""))]


def derive_widb(rec, ex, dest_dir, http, P):
    rows, projects, _ = C.widb_table(C.Ctx(http, argparse.Namespace(limit=0)))
    pid = ex.get("project_id")
    pj = projects.get(pid, {})
    sel = []
    for r in rows:
        if r.get("Project_ID") != pid:
            continue
        text = " ".join([r.get("Sample_Comments") or "", r.get("Site_Name") or "", r.get("Site_ID") or "", pj.get("Project_Name") or ""])
        if C.WIDB_RX.search(text):
            sel.append(r)
    f = dest_dir / f"wiDB_project_{pid}_permafrost_samples.csv"
    fields = list(rows[0].keys()) if rows else []
    L.write_csv(f, sel, fields)
    f2 = dest_dir / f"wiDB_project_{pid}_project.csv"
    L.write_csv(f2, [pj], list(pj.keys()) or ["Project_ID"])
    return [(f, f"wiDB API download.php?minLat=25, rows of project {pid} whose comments / site name match permafrost words "
                f"({len(sel)} of {sum(1 for r in rows if r.get('Project_ID') == pid)} samples of the project)",
             C.WIDB + "/download.php?minLat=25"), (f2, "wiDB project table row", C.WIDB + "/download.php?minLat=25")]


def derive_biosample(rec, ex, dest_dir, http, cap=20000):
    """BioSample attribute table (TSV) of one BioProject through E-utilities (esearch + efetch, 3 requests/s)."""
    acc = rec["id"]
    uid = str(ex.get("uid") or "")
    if not uid:                                                  # the BioSample [BioProject] filter takes the numeric UID
        r0 = http.get(C.EUTILS + "/esearch.fcgi", repo="ncbi", max_age_days=14,
                      params={"db": "bioproject", "term": f"{acc}[BioProject]", "retmax": 1, "retmode": "json"})
        found = r0.json()["esearchresult"].get("idlist") or []
        uid = found[0] if found else ""
    lk = http.get(C.EUTILS + "/elink.fcgi", repo="ncbi", method="POST", max_age_days=14, timeout=120,
                  data={"dbfrom": "bioproject", "db": "biosample", "cmd": "neighbor", "retmode": "json", "id": uid})
    all_ids = [i for ls in lk.json().get("linksets") or [] for d in ls.get("linksetdbs") or []
               if d.get("linkname") == "bioproject_biosample" for i in d.get("links") or []]
    count, ids = len(all_ids), all_ids[:cap]
    if not ids:
        raise RuntimeError(f"no BioSample is linked to {acc} (uid {uid or '?'}): samples not released, or an ENA-only project")
    rows, cols = [], OrderedDict()
    import xml.etree.ElementTree as ET
    for i in range(0, len(ids), 200):
        x = http.get(C.EUTILS + "/efetch.fcgi", repo="ncbi", method="POST", max_age_days=14, timeout=180,
                     data={"db": "biosample", "id": ",".join(ids[i:i + 200]), "rettype": "full", "retmode": "xml"})
        root = ET.fromstring(x.body)
        for bs in root.iter("BioSample"):
            row = {"biosample": bs.get("accession", ""), "title": (bs.findtext("Description/Title") or ""),
                   "organism": (bs.find("Description/Organism").get("taxonomy_name") if bs.find("Description/Organism") is not None else ""),
                   "submission_date": bs.get("submission_date", "")}
            for at in bs.iter("Attribute"):
                name = at.get("harmonized_name") or at.get("attribute_name") or "attr"
                row[name] = (at.text or "").strip()
                cols[name] = 1
            rows.append(row)
    fields = ["biosample", "title", "organism", "submission_date"] + list(cols)
    f = dest_dir / f"{acc}_biosample_attributes.tsv"
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    note = f"NCBI E-utilities elink bioproject->biosample + efetch for {acc}: {len(rows)} of {count} BioSamples" + (" (capped)" if count > cap else "")
    return [(f, note, f"{C.EUTILS}/elink.fcgi?dbfrom=bioproject&db=biosample&id={uid}")]


def inspect_zip(path):
    """(members_by_ext, n_members) of a zip file; tabular members are the ones the adapters can read."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
    return Counter(L.ext_of(n) or "(none)" for n in names), len(names)


def dryad_auth_for(a):
    """The Dryad credentials of this run, or None. They are popped from os.environ (or read from the authors' key file when the
    environment has none) and never printed: only booleans are logged."""
    try:
        auth = L.DryadAuth.from_environment(a.keys_file, a.dryad_base)
    except ValueError as e:
        sys.exit(str(e))
    k = auth.kinds() if auth else {"token": False, "api_account": False}
    log(f"Dryad credentials: token={'yes' if k['token'] else 'no'}, API account={'yes' if k['api_account'] else 'no'}"
        + ("" if auth else " -> Dryad files stay on the PI list"))
    return auth


def check_dryad_auth(auth):
    """One call to Dryad's documented test endpoint (GET /api/v2/test) so that a wrong credential is reported before the files
    are requested. Advisory: the download loop still decides. Returns accepted | rejected | inconclusive; only that word
    is logged."""
    try:
        h = auth.headers()
    except L.DryadAuthError as e:
        log(f"Dryad credential check: {e}")
        return "rejected"
    req = urllib.request.Request(auth.base + "/api/v2/test", headers={"Accept": "application/json", "User-Agent": auth.ua, **h})
    try:
        with urllib.request.build_opener(L._NoRedirect()).open(req, timeout=60) as r:
            res = "accepted" if r.status == 200 else "inconclusive"
    except urllib.error.HTTPError as e:
        res = "rejected" if e.code == 401 else "inconclusive"
    except (urllib.error.URLError, OSError, ValueError):
        res = "inconclusive"
    log(f"Dryad credential check (GET /api/v2/test): {res}")
    return res


def only_repo_labels(a):
    """--only (connector names, e.g. dryad) and --only-repos (labels of the repo column) as one set of repo labels."""
    labels = {x.strip() for x in (a.only_repos or "").split(",") if x.strip()}
    for name in [x.strip() for x in (a.only or "").split(",") if x.strip()]:
        labels.update(C.CONNECTOR_REPOS.get(name, [name]))
    return labels


def stage_download(a):
    P = paths(a)
    rows, screened = load_screened(P)
    if not screened and not a.all_open:
        sys.exit("hpc/out/discovery_screened.csv not found: run the GPU screening first (or pass --all-open to download every open "
                 "candidate without screening)")
    extras = load_extras(P)
    http = Http(cache_dir=P["cache"], refresh=False, max_age_days=a.cache_days)
    max_file, max_ds, max_total = a.max_file_mb * 1_000_000, a.max_dataset_mb * 1_000_000, int(a.max_total_gb * 1e9)
    mf_path = P["raw"] / "manifest.csv"
    done = {(r["repo"], r["dataset_id"], r["file"]) for r in L.read_csv(mf_path) if r.get("sha256")} if mf_path.exists() else set()
    only = only_repo_labels(a)
    auth = dryad_auth_for(a)                       # None without credentials: Dryad then stays registration-only (list for the authors)
    dryad_off, dryad_denied = False, 0             # the credentials were rejected: stop asking Dryad for the rest of the run
    sel = []
    for r in rows:
        ex = extras.get((r["repo"], r["id"]), {})
        verdict = (r.get("sample_data") or "").lower()
        if only and r["repo"] not in only:
            continue
        wanted = verdict in ("yes", "likely") or a.all_open or ex.get("force")
        open_ok = r.get("access") == "open" and r["repo"] != "Dryad"
        dryad_ok = r["repo"] == "Dryad" and auth is not None        # whatever the access column says: Dryad files need the credentials
        if wanted and (open_ok or dryad_ok):
            sel.append((r, ex))
    log(f"{len(sel)} records selected (screened yes/likely or forced; access open, or Dryad with credentials)"
        + (f"; only {sorted(only)}" if only else ""))
    dryad_check = "not_run"
    if auth is not None and not a.dry_run and any(r["repo"] == "Dryad" for r, _ in sel):
        dryad_check = check_dryad_auth(auth)
    stats = Counter()
    skipped = Counter()
    blocked_hosts = set()
    total = 0
    for r, ex in sel:
        if total >= max_total:
            log("total byte cap reached")
            break
        is_dryad = r["repo"] == "Dryad"
        if is_dryad:
            r = dict(r, licence=C.dryad_licence(r.get("licence")))      # Dryad data are CC0: the manifest rows carry the licence
        ddir = P["raw"] / L.slug(r["repo"]) / L.slug(r["id"])
        log(f"{r['repo']} / {r['id'][:60]}: {len(ex.get('files') or [])} files listed")
        new_rows, ds_bytes, ds_files, attempted, ds_done = [], 0, 0, 0, 0
        stats["datasets"] += 1
        if a.dry_run and ex.get("derived"):
            stats["would_derive_" + ex["derived"]] += 1
            continue
        try:
            if ex.get("derived") == "igsn":
                items = derive_igsn(r, ex, ddir_mk(ddir), http)
            elif ex.get("derived") == "widb":
                items = derive_widb(r, ex, ddir_mk(ddir), http, P)
            elif ex.get("derived") == "biosample":
                items = derive_biosample(r, ex, ddir_mk(ddir), http)
            else:
                items = None
        except Exception as e:
            stats["derive_failed"] += 1
            new_rows.append({"repo": r["repo"], "dataset_id": r["id"], "file": "(derived table)", "url": r.get("url", ""),
                             "retrieved_utc": L.now_utc(), "http_status": "error", "licence": r.get("licence", ""),
                             "note": L.short_exc(e, 200)})
            L.append_csv(mf_path, new_rows, MANIFEST_FIELDS)
            continue
        if items is not None:
            for f, note, url in items:
                if (r["repo"], r["id"], f.name) in done:
                    continue
                h = hashlib.sha256(f.read_bytes()).hexdigest()
                new_rows.append({"repo": r["repo"], "dataset_id": r["id"], "file": f.name, "url": url, "retrieved_utc": L.now_utc(),
                                 "sha256": h, "bytes": f.stat().st_size, "http_status": "derived", "licence": r.get("licence", ""),
                                 "note": note})
                stats["files"] += 1
                stats["bytes"] += f.stat().st_size
            L.append_csv(mf_path, new_rows, MANIFEST_FIELDS)
            continue
        used_names = set()
        for fe in ex.get("files") or []:
            fmt = fe.get("fmt") or ""
            name = L.slug(fe.get("name") or fe.get("url", "").rsplit("/", 1)[-1] or "file")
            if name in used_names:                                # two files of one dataset with the same name (different folders)
                stem, dot, ext = name.rpartition(".")
                name = f"{stem}_{len(used_names)}.{ext}" if dot else f"{name}_{len(used_names)}"
            used_names.add(name)
            if (r["repo"], r["id"], name) in done:
                stats["already_done"] += 1
                ds_done += 1
                continue
            if not fe.get("url"):
                skipped["no url"] += 1
                continue
            is_tab = fmt in L.TABULAR_EXT or (a.include_txt and fmt in ("txt", "dat"))
            if not (is_tab or fmt == "zip"):
                skipped[f"format {fmt or 'unknown'}"] += 1
                continue
            if fe.get("note") == "restricted":
                skipped["restricted file"] += 1
                continue
            size = fe.get("size")
            if size and int(size) > max_file:
                skipped["file over size cap"] += 1
                new_rows.append(_mrow(r, name, fe, "", 0, "", f"skipped: {size} bytes over cap {max_file}"))
                continue
            if ds_bytes + (int(size) if size else 0) > max_ds:
                skipped["dataset over size cap"] += 1
                continue
            if ds_files >= a.max_files:                       # keeps the file count (inode quota on work / scratch) under control
                skipped["dataset over file-count cap"] += 1
                continue
            if a.dry_run:
                stats["would_download"] += 1
                continue
            if is_dryad and dryad_off:
                new_rows.append(_mrow(r, name, fe, "", 0, "denied", "Dryad credentials rejected earlier in this run; not retried"))
                stats["dryad_denied"] += 1
                continue
            host = urlparse(fe["url"]).netloc.lower()
            if host in blocked_hosts:
                new_rows.append(_mrow(r, name, fe, "", 0, "blocked", f"{host} answered a bot-check page earlier in this run; not retried, not bypassed"))
                stats["blocked"] += 1
                continue
            attempted += 1
            try:
                # Dryad: bearer token in the header, only to the Dryad host (taken off the redirect to S3); an expired or
                # rejected token (HTTP 401) is replaced once
                secret = (auth.headers(), auth.hosts) if is_dryad else None
                res = http.download(fe["url"], ddir / name, max_file, secret=secret)
                if is_dryad and res["status"] == 401 and auth.refresh():
                    secret = (auth.headers(), auth.hosts)
                    res = http.download(fe["url"], ddir / name, max_file, secret=secret)
            except BotCheck as e:
                blocked_hosts.add(host)
                new_rows.append(_mrow(r, name, fe, "", 0, "blocked", f"bot-check, not bypassed: {e}"))
                stats["blocked"] += 1
                continue
            except L.DryadAuthError as e:
                dryad_off = True
                new_rows.append(_mrow(r, name, fe, "", 0, "denied", L.redact(f"Dryad credentials rejected: {e}", strict=True)))
                stats["dryad_denied"] += 1
                log(f"Dryad: {e}; no further Dryad downloads in this run")
                continue
            note = res["note"]
            if is_dryad:
                if res["status"] == 401:
                    dryad_denied += 1
                    note = "Dryad credentials rejected (HTTP 401)"
                    if dryad_denied >= 3:
                        dryad_off = True
                        log("Dryad: the credentials were rejected 3 times in a row; no further Dryad downloads in this run")
                elif res["status"] == 403:
                    note = "Dryad refused this file (HTTP 403): restricted or embargoed, not a credential problem"
                elif res["sha256"]:
                    dryad_denied = 0
            if res["sha256"] and fmt == "zip":
                try:
                    members, n = inspect_zip(ddir / name)
                except zipfile.BadZipFile:
                    members, n = Counter(), 0
                tabular = sum(v for k, v in members.items() if k in L.TABULAR_EXT or (a.include_txt and k in ("txt", "dat")))
                note = f"zip members: {dict(members.most_common(8))}"
                if not tabular:
                    (ddir / name).unlink(missing_ok=True)
                    note = "zip removed, no tabular member: " + note
                    skipped["zip without tabular members"] += 1
                    new_rows.append(_mrow(r, name, fe, res["sha256"], res["bytes"], res["status"], note))
                    continue
            want = (fe.get("sha256") or "").lower()
            if res["sha256"] and want and want != res["sha256"]:      # the repository's own digest (Dryad lists sha-256)
                note = (note + " | " if note else "") + "sha256 differs from the repository digest"
                stats["digest_mismatch"] += 1
            if res["sha256"]:
                stats["files"] += 1
                stats["bytes"] += res["bytes"]
                ds_bytes += res["bytes"]
                ds_files += 1
                total += res["bytes"]
            else:
                stats["failed"] += 1
            new_rows.append(_mrow(r, name, fe, res["sha256"], res["bytes"], res["status"], note))
            log(f"      {name[:50]}: {res['bytes']} B, HTTP {res['status']} {note[:70]}")
        if is_dryad and not a.dry_run and attempted == 0 and ds_files == 0 and ds_done == 0 and not dryad_off:
            # nothing in this dataset is a CSV / TSV / XLSX / zip: handled, so that it leaves the authors list
            new_rows.append(_mrow(r, "(no tabular file)", {"url": r.get("url", "")}, "", 0, "none",
                                  "no CSV / TSV / XLSX / zip file to fetch in this dataset"))
        if new_rows:
            L.append_csv(mf_path, new_rows, MANIFEST_FIELDS)
    L.write_csv(P["out"] / "manifest_discovery.csv", L.read_csv(mf_path) if mf_path.exists() else [], MANIFEST_FIELDS)
    kinds = auth.kinds() if auth else {"token": False, "api_account": False}
    dl = {"selected_records": len(sel), **{k: v for k, v in stats.items()}, "skipped": dict(skipped), "finished_utc": L.now_utc(),
          "only": sorted(only), "dryad_credentials_present": kinds, "dryad_credential_check": dryad_check,
          "caps": {"max_file_mb": a.max_file_mb, "max_dataset_mb": a.max_dataset_mb, "max_total_gb": a.max_total_gb}}
    suffix = "_" + L.slug("+".join(sorted(only)), 40) if only else ""      # a restricted rerun keeps the main download summary
    (P["out"] / f"summary_discovery_download{suffix}.json").write_text(json.dumps(dl, indent=1), encoding="utf-8")
    log(json.dumps(dl))
    if not a.dry_run:
        profile(a, P)
    summarize(a, P)


def ddir_mk(d):
    d.mkdir(parents=True, exist_ok=True)
    return d


def _mrow(r, name, fe, sha, nbytes, status, note):
    return {"repo": r["repo"], "dataset_id": r["id"], "file": name, "url": fe.get("url", ""), "retrieved_utc": L.now_utc(), "sha256": sha,
            "bytes": nbytes, "http_status": status, "licence": r.get("licence", ""), "note": note}


# ------------------------------------------------------------------------------------------------ profile
def lat_stats(path):
    """Share of rows north of 55 N for a table with a latitude column (first 300k rows); None when not possible."""
    try:
        ext = L.ext_of(Path(path).name)
        vals = []
        if ext in ("csv", "tsv", "tab", "txt"):
            with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
                head = f.readline()
                f.seek(0)
                delim = "\t" if head.count("\t") > head.count(",") else ","
                rd = csv.DictReader(f, delimiter=delim)
                col = next((c for c in (rd.fieldnames or []) if re.fullmatch(r"(?i)lat(itude)?[_ ]?(dd|deg)?", PR.norm_col(c))), None)
                if not col:
                    return None
                for i, row in enumerate(rd):
                    if i > 300000:
                        break
                    try:
                        vals.append(float(row[col]))
                    except (TypeError, ValueError):
                        pass
        elif ext in ("xlsx", "xlsm"):
            import openpyxl                                                      # type: ignore
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            for ws in wb.worksheets:
                it = ws.iter_rows(values_only=True)
                rows = [next(it, None) for _ in range(40)]
                rows = [r for r in rows if r]
                if not rows:
                    continue
                hi = PR.header_index([[("" if v is None else str(v)) for v in r] for r in rows])
                hdr = [PR.norm_col(c) for c in rows[hi]]
                idx = next((i for i, c in enumerate(hdr) if re.fullmatch(r"lat(itude)?(_?dd|_?deg)?", c)), None)
                if idx is None:
                    continue
                for r in rows[hi + 1:]:
                    if r and idx < len(r) and isinstance(r[idx], (int, float)):
                        vals.append(float(r[idx]))
                for r in it:
                    if r and idx < len(r) and isinstance(r[idx], (int, float)):
                        vals.append(float(r[idx]))
                    if len(vals) > 300000:
                        break
                break
            wb.close()
        else:
            return None
        if not vals:
            return None
        return {"n_with_latitude": len(vals), "n_north_of_55": sum(1 for v in vals if v >= 55), "n_north_of_60": sum(1 for v in vals if v >= 60)}
    except Exception:
        return None


def profile(a, P):
    rows = []
    raw = P["raw"]
    if not raw.exists():
        return
    tmp = P["tmp"]
    for repo_dir in sorted(p for p in raw.iterdir() if p.is_dir()):
        for ds_dir in sorted(p for p in repo_dir.iterdir() if p.is_dir()):
            for f in sorted(ds_dir.rglob("*")):
                if not f.is_file() or f.name.endswith(".part"):
                    continue
                disp = str(f.relative_to(raw)).replace("\\", "/")
                ext = L.ext_of(f.name)
                cand = []
                if ext == "zip":
                    try:
                        with zipfile.ZipFile(f) as z:
                            for info in z.infolist():
                                e2 = L.ext_of(info.filename)
                                if info.is_dir() or e2 not in (L.TABULAR_EXT | {"txt", "dat"}) or info.file_size > 400_000_000:
                                    continue
                                t = tmp / ("z_" + L.slug(info.filename, 120))
                                with z.open(info) as src, open(t, "wb") as dst:
                                    while True:
                                        b = src.read(1 << 20)
                                        if not b:
                                            break
                                        dst.write(b)
                                cand.append((t, f"{disp}!{info.filename}", True))
                    except zipfile.BadZipFile:
                        continue
                elif ext in L.TABULAR_EXT | {"txt", "dat"}:
                    cand.append((f, disp, False))
                for path, display, is_tmp in cand:
                    for pr in PR.profile_file(path, display):
                        pr["repo"], pr["dataset_id"] = repo_dir.name, ds_dir.name
                        if repo_dir.name.lower().startswith("mega14c") or "mega14c" in display.lower():
                            ls = lat_stats(path)
                            if ls:
                                pr["lat_stats"] = ls
                        rows.append(pr)
                    if is_tmp:
                        Path(path).unlink(missing_ok=True)
    clusters = PR.cluster_layouts([r for r in rows if r.get("columns")])
    fmt_fields = ["repo", "dataset_id", "file", "ext", "sheet", "bytes", "n_sheets", "n_rows", "n_cols", "delimiter", "encoding", "header_row",
                  "archetype", "cluster", "roles", "columns_first_30", "error"]
    for r in rows:
        r["columns_first_30"] = "; ".join(r.get("columns", [])[:30])
    L.write_csv(P["out"] / "discovery_formats.csv", rows, fmt_fields)
    L.write_csv(P["out"] / "discovery_layouts.csv", clusters,
                ["cluster", "n_tables", "n_files", "repos", "archetype", "median_cols", "rows_total", "role_coverage", "common_columns",
                 "example_file", "example_columns"])
    prof = {"tables": len([r for r in rows if r.get("columns")]), "files_with_error": sum(1 for r in rows if r.get("error")),
            "by_ext": dict(Counter(r["ext"] for r in rows)), "by_archetype": dict(Counter(r.get("archetype") for r in rows if r.get("columns"))),
            "by_repo_tables": dict(Counter(r["repo"] for r in rows if r.get("columns"))),
            "clusters": [{k: c[k] for k in ("cluster", "n_tables", "archetype", "median_cols", "role_coverage", "common_columns", "example_file")}
                         for c in clusters[:25]],
            "lat_stats": {r["file"]: r["lat_stats"] for r in rows if r.get("lat_stats")},
            "top_columns": Counter(PR.norm_col(c) for r in rows for c in r.get("columns", [])).most_common(60)}
    (P["out"] / "summary_discovery_profile.json").write_text(json.dumps(prof, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"profile: {prof['tables']} tables, archetypes {prof['by_archetype']}")
    return prof


def stage_profile(a):
    P = paths(a)
    profile(a, P)
    summarize(a, P)


# ------------------------------------------------------------------------------------------------ summary, list for the authors
def summarize(a, P):
    out = P["out"]
    rows, screened = load_screened(P) if (out / "discovery_candidates.csv").exists() else ([], False)
    extras = load_extras(P)
    status_rows = L.read_csv(out / "discovery_repo_status.csv") if (out / "discovery_repo_status.csv").exists() else []
    all_hits = L.read_csv(out / "discovery_all_hits.csv") if (out / "discovery_all_hits.csv").exists() else []
    summary = {"generated_utc": L.now_utc(), "screened": screened}
    # per repository
    per = defaultdict(Counter)
    for h in all_hits:
        per[h["repo"]]["hits_kept_by_connector"] += 1
        per[h["repo"]][("known_" + h["known_kind"]) if h["known_kind"] else "new"] += 1
    def num(v):
        try:
            f = float(v)
            return int(f) if f == int(f) else f
        except (TypeError, ValueError):
            return v
    summary["connectors"] = {s["connector"]: {k: (num(s.get(k)) if k not in ("status", "error", "notes") else s.get(k))
                                              for k in ("status", "raw_hits", "kept", "new", "known_held", "known_inventoried",
                                                        "known_lead_kept", "duplicates", "requests_net", "requests_cache",
                                                        "seconds", "error", "notes")} for s in status_rows}
    summary["by_repo"] = {k: dict(v) for k, v in sorted(per.items())}
    summary["totals"] = {"hits_kept": len(all_hits), "new_candidates": len(rows),
                         "known": dict(Counter(h["known_kind"] or "new" for h in all_hits))}
    # Polar Data Catalogue block (numbers asked for in the hand-over)
    pdc_status = next((s for s in status_rows if s["connector"] == "pdc"), None)
    if pdc_status:
        pdc = [h for h in all_hits if h["repo"] == "Polar Data Catalogue"]
        extra = {}
        sp = P["hits"] / "pdc.status.json"
        if sp.exists():
            extra = json.loads(sp.read_text(encoding="utf-8")).get("extra", {}).get("Polar Data Catalogue", {})
        summary["polar_data_catalogue"] = {
            "catalogue_records_read": extra.get("catalogue_records"), "pages_read": extra.get("catalogue_pages"),
            "records_matching_permafrost_or_sample_vocabulary": len(pdc), "of_which_strong_permafrost_vocabulary": sum(1 for h in pdc if h["strong"] in ("True", "true", True)),
            "known_to_the_project": dict(Counter(h["known_kind"] for h in pdc if h["known_kind"])), "new_to_the_project": sum(1 for h in pdc if not h["known_kind"] or h["known_kind"] == "lead"),
            "status": pdc_status["status"], "error": pdc_status.get("error", "")}
    # screening
    if screened:
        summary["screening"] = {"by_answer": dict(Counter((r.get("sample_data") or "").lower() for r in rows)),
                                "by_repo_yes_likely": dict(Counter(r["repo"] for r in rows if (r.get("sample_data") or "").lower() in ("yes", "likely"))),
                                "by_data_format": dict(Counter((r.get("data_format") or "").lower() for r in rows if (r.get("sample_data") or "").lower() in ("yes", "likely"))),
                                "model": next((r.get("model") for r in rows if r.get("model")), "")}
    # downloads, profile
    for key, fn in (("download", "summary_discovery_download.json"), ("profile", "summary_discovery_profile.json")):
        if (out / fn).exists():
            summary[key] = json.loads((out / fn).read_text(encoding="utf-8"))
    reruns = {fp.stem[len("summary_discovery_download_"):]: json.loads(fp.read_text(encoding="utf-8"))
              for fp in sorted(out.glob("summary_discovery_download_*.json"))}
    if reruns:
        summary["download_reruns"] = reruns                      # e.g. 'Dryad': download --only dryad after the credentials arrived
    mf = out / "manifest_discovery.csv"
    latest = {}                                                  # the latest manifest row of every file wins
    if mf.exists():
        for b in L.read_csv(mf):
            latest[(b["repo"], b["dataset_id"], b["file"])] = b
    handled, rejected = set(), set()
    for (repo, did, _f), b in latest.items():
        if (b.get("sha256") and b.get("http_status") in ("200", "derived")) or b.get("http_status") == "none":
            handled.add((repo, did))                             # a file fetched, or nothing to fetch in the dataset
        if b.get("http_status") == "denied" or "credentials rejected" in (b.get("note") or "").lower():
            rejected.add((repo, did))
    if mf.exists():
        m = L.read_csv(mf)
        summary["manifest"] = {"rows": len(m), "files_with_sha256": sum(1 for r in m if r.get("sha256")), "bytes": sum(int(r["bytes"] or 0) for r in m if r.get("sha256")),
                               "datasets": len({(r["repo"], r["dataset_id"]) for r in m if r.get("sha256")}),
                               "by_repo": dict(Counter(r["repo"] for r in m if r.get("sha256")))}
    # list for the authors: registration / request, plus repositories that could not be queried
    pi, pdf = [], []
    for r in rows:
        ex = extras.get((r["repo"], r["id"]), {})
        verdict = (r.get("sample_data") or "").lower()
        wanted = (verdict in ("yes", "likely")) if screened else True
        key = (r["repo"], r["id"])
        if r["repo"] == "Dryad" and key in handled and key not in rejected:
            continue                                  # fetched with the authors' Dryad credentials (or nothing to fetch): off the authors list
        if wanted and (r.get("access") in ("registration", "request") or r["repo"] == "Dryad"):
            note = ex.get("access_note") or L.pi_note_for_access(r["access"] if r.get("access") in ("registration", "request") else "registration")
            how = ("register / log in at the repository and download by hand, or send us the account route"
                   if r["access"] != "request" else "ask the data owner / repository (contact on the record page)")
            if r["repo"] == "Dryad":
                how = ("download by hand from the dataset page, or store Dryad credentials with hpc/set_tdm_key.sh (dryad, or dryad-id "
                       "and dryad-secret) and run: sbatch hpc/jobs/discover.sbatch download --only dryad")
                if key in rejected:
                    note = "the Dryad credentials were rejected (HTTP 401) in the last download: check the token / API account; " + note
            pi.append({"repo": r["repo"], "id": r["id"], "doi": r["doi"], "title": r["title"], "url": r["url"],
                       "access": r["access"] if r["access"] in ("registration", "request") else "registration",
                       "access_note": note, "sample_data": verdict or "(not screened)",
                       "families": r.get("families", ""), "region": r["region"], "formats": r["formats"], "n_files": r["n_files"], "licence": r["licence"],
                       "reason": r.get("reason", ""), "year": ex.get("year", ""), "how_to_get": how})
        files = ex.get("files") or []
        if wanted and (ex.get("kind") == "document" or (files and all(f.get("fmt") in ("pdf", "doc", "docx") for f in files))):
            pdf.append({"repo": r["repo"], "id": r["id"], "title": r["title"], "url": r["url"], "pdf_urls": " | ".join(f["url"] for f in files if f.get("url"))[:600],
                        "sample_data": verdict or "(not screened)", "reason": r.get("reason", "")})
    for s in status_rows:
        if s["status"] in ("blocked", "blocked_fallback", "rate_limited", "error") or (s["connector"] in ("gold", "iodp_bcr")):
            pi.append({"repo": s["connector"], "id": "(repository)", "title": s["description"], "url": "", "access": "manual",
                       "access_note": (s.get("error") or s.get("notes") or "")[:400], "sample_data": "n/a",
                       "how_to_get": {"gold": "export 'ecosystem = permafrost' from the GOLD web interface after a JGI login, or send us the file",
                                      "iodp_bcr": "sample requests to bcr@marum.de; inventory at xdis.marum.de (web interface only)",
                                      "sciencebase": "site answers with a bot-check page from this network; the USGS DOIs were taken from DataCite instead"
                                      }.get(s["connector"], "see error; rerun later or ask the repository")})
    if latest:                                                # files that answered a bot-check page: the authors fetches them by hand
        by_ds = defaultdict(list)
        for b in latest.values():
            if b.get("http_status") == "blocked":
                by_ds[(b["repo"], b["dataset_id"])].append(b["url"])
        titles = {(r["repo"], r["id"]): r for r in rows}
        for (repo, did), urls in by_ds.items():
            t = titles.get((repo, did), {})
            pi.append({"repo": repo, "id": did, "doi": t.get("doi", ""), "title": t.get("title", ""), "url": t.get("url", ""), "access": "manual",
                       "access_note": "download blocked by a bot-check page (not bypassed): " + " | ".join(dict.fromkeys(urls))[:700],
                       "sample_data": (t.get("sample_data") or "").lower() or "(not screened)", "families": t.get("families", ""),
                       "region": t.get("region", ""), "formats": t.get("formats", ""), "n_files": t.get("n_files", ""),
                       "licence": t.get("licence", ""), "reason": t.get("reason", ""), "year": "",
                       "how_to_get": "open the URLs in a normal browser (the site's own bot-check) and save the files, or ask the data owner"})
    L.write_csv(out / "discovery_for_pi.csv", pi, ["repo", "id", "doi", "title", "url", "access", "access_note", "sample_data", "families",
                                                   "region", "formats", "n_files", "licence", "reason", "year", "how_to_get"])
    L.write_csv(out / "discovery_pdf_candidates.csv", pdf, ["repo", "id", "title", "url", "pdf_urls", "sample_data", "reason"])
    summary["for_pi"] = {"rows": len(pi), "by_repo": dict(Counter(p["repo"] for p in pi)), "by_access": dict(Counter(p["access"] for p in pi))}
    dry = [r for r in rows if r["repo"] == "Dryad"]
    if dry:
        summary["dryad"] = {"candidates": len(dry),
                            "datasets_fetched": sum(1 for r in dry if ("Dryad", r["id"]) in handled and ("Dryad", r["id"]) not in rejected),
                            "datasets_credentials_rejected": sum(1 for r in dry if ("Dryad", r["id"]) in rejected),
                            "files_on_disk": sum(1 for (repo, _d, _f), b in latest.items() if repo == "Dryad" and b.get("sha256")),
                            "still_on_the_pi_list": sum(1 for p in pi if p["repo"] == "Dryad")}
    summary["pdf_candidates"] = len(pdf)
    (out / "summary_discovery.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"summary_discovery.json written ({len(rows)} candidates, {len(pi)} rows for the PI, {len(pdf)} document candidates)")
    return summary


def stage_summarize(a):
    summarize(a, paths(a))


def stage_list(a):
    for n, (fn, desc) in C.CONNECTORS.items():
        print(f"{n:12s} {desc}")


def main():
    L.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="stage", required=True)
    for name, fn in (("discover", stage_discover), ("assemble", stage_assemble), ("download", stage_download),
                     ("profile", stage_profile), ("summarize", stage_summarize), ("list", stage_list)):
        p = sub.add_parser(name)
        add_common(p)
        if name == "download":
            p.add_argument("--all-open", action="store_true", help="download every open candidate, without the screening verdict")
            p.add_argument("--only-repos", default="", help="comma list of repo names (as in the repo column)")
            p.add_argument("--max-file-mb", type=int, default=500)
            p.add_argument("--max-dataset-mb", type=int, default=2000)
            p.add_argument("--max-files", type=int, default=60, help="max files fetched per dataset (zip archives count as one)")
            p.add_argument("--max-total-gb", type=float, default=50)
            p.add_argument("--include-txt", action="store_true", help="also fetch .txt / .dat files (often READMEs)")
            p.add_argument("--keys-file", default=L.KEYS_FILE, help="the PI's key file; only DRYAD_TOKEN or DRYAD_CLIENT_ID + "
                           "DRYAD_CLIENT_SECRET are read from it, when the environment has none (default %(default)s)")
            p.add_argument("--dryad-base", default="https://datadryad.org", help="Dryad host for the token request (tests: a loopback mock)")
            p.add_argument("--dry-run", action="store_true")
        p.set_defaults(fn=fn)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
