#!/bin/bash
# The whole GSC / CRREL harvest as two dependency chains (what was run on 2026-10-13/14, in order). Run on an Albedo login node, in the work mirror:
#   bash hpc/jobs/gsc_crrel_chain.sh gsc              GSC Open Files and related series (OSTR)
#   bash hpc/jobs/gsc_crrel_chain.sh crrel            CRREL / SIPRE / ACFEL reports (ERDC Knowledge Core + archive.org DTIC mirror)
#   bash hpc/jobs/gsc_crrel_chain.sh both
#   DRY=1 bash hpc/jobs/gsc_crrel_chain.sh both       prints the sbatch lines, submits nothing
# Every step is resumable and only does what is missing, so the chain can be submitted again after an outage or a failed step. Test jobs of 30 minutes:
# add --qos=30min -t 00:25:00 to the sbatch line of one step. Nothing in the chain sends a contact address: hpc/jobs/gsc_crrel.sbatch removes MAILTO.
# After the text jobs, screening (GPU, appends to hpc/out/screen_fulltext.jsonl, so it shares the job name psdb_screen_ft and uses --dependency=singleton):
#   sbatch -J psdb_screen_ft --dependency=afterok:<gsc text job>:<crrel text job>,singleton hpc/jobs/screen_fulltext.sbatch
# Table extraction is NOT part of the chain (hpc/jobs/extract_tables_chain.sh, see the report).
J=/path/to/psdb/hpc/jobs
RUN="$J/gsc_crrel.sbatch"
sub() {   # sub <job name> <sbatch options...> -- <command words after the runner>
  local name="$1"; shift
  local opts=()
  while [ "$1" != "--" ]; do opts+=("$1"); shift; done
  shift
  if [ -n "$DRY" ]; then echo "sbatch --parsable -J $name ${opts[*]} $*" >&2; echo "DRY_$name"; return; fi
  sbatch --parsable -J "$name" "${opts[@]}" "$@"
}

chain_gsc() {
  local e s f h t m m2
  e=$(sub psdb_gsc_enum -t 02:00:00 -c 1 --mem=8G -- "$RUN" hpc/fetch_gsc.py enumerate)                                      # 4 topical queries over OSTR, ~25 min
  s=$(sub psdb_gsc_select --dependency=afterok:$e -t 00:30:00 -c 1 --mem=8G -- "$RUN" hpc/fetch_gsc.py select)               # scores, series, ids -> gsc_inventory.csv
  f=$(sub psdb_gsc_files --dependency=afterok:$s -t 04:00:00 -c 1 --mem=6G -- "$RUN" hpc/fetch_gsc.py files)                # bitstream list + zip members, ~45 min
  h=$(sub psdb_gsc_harvest --dependency=afterok:$f -- "$J/gsc_harvest.sbatch")                                          # select, parents, select, files, download (2 passes), adopt, lists
  t=$(sub psdb_gsc_text --dependency=afterok:$h -- "$J/gsc_crrel_text.sbatch" gsc)                                      # extract_text + Tesseract + lists
  m=$(sub psdb_export_mdb --dependency=afterok:$h -- "$J/export_mdb.sbatch")                                            # OF 3912 Access tables -> CSV (structure only)
  m2=$(sub psdb_export_mdb_all -t 04:00:00 -c 2 --mem=16G --dependency=afterok:$h -- "$J/export_mdb.sbatch" --src /path/to/psdb_data/raw/gsc --dst /path/to/psdb_data/raw/gsc/_mdb_csv --summary /path/to/psdb/hpc/out/gsc_mdb_structure.json)
  echo "gsc: enum=$e select=$s files=$f harvest=$h text=$t export_mdb=$m export_mdb_all=$m2" >&2
  GSC_TEXT_JOB=$t
}

chain_crrel() {
  local ee ei s fi di fe de t
  ee=$(sub psdb_crrel_enum_erdc --qos=30min -t 00:30:00 -c 1 --mem=6G -- "$RUN" hpc/fetch_crrel.py enumerate --only erdc)  # 3 communities, Crawl-delay 10 s, ~6 min
  ei=$(sub psdb_crrel_enum_ia --qos=30min -t 00:30:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py enumerate --only ia)       # archive.org queries, ~1 min
  s=$(sub psdb_crrel_select --dependency=afterok:$ee:$ei -t 00:30:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py select)
  fi=$(sub psdb_crrel_files_ia --dependency=afterok:$s -t 00:30:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py files --source ia)
  di=$(sub psdb_crrel_dl_ia --dependency=afterok:$fi -t 02:00:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py download --source ia --max-pdf-mb 250)
  fe=$(sub psdb_crrel_files_erdc --dependency=afterok:$di -t 04:00:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py files --source erdc)      # 1 request per 10 s
  de=$(sub psdb_crrel_dl_erdc --dependency=afterok:$fe -t 08:00:00 -c 1 --mem=4G -- "$RUN" hpc/fetch_crrel.py download --source erdc)      # 1 PDF per 10 s
  t=$(sub psdb_crrel_text --dependency=afterany:$de -t 10:00:00 -c 16 --mem=32G -- "$J/gsc_crrel_text.sbatch" crrel)
  echo "crrel: enum_erdc=$ee enum_ia=$ei select=$s files_ia=$fi dl_ia=$di files_erdc=$fe dl_erdc=$de text=$t" >&2
  CRREL_TEXT_JOB=$t
}

case "$1" in
  gsc) chain_gsc ;;
  crrel) chain_crrel ;;
  both) chain_gsc; chain_crrel ;;
  *) echo "usage: [DRY=1] bash $0 gsc|crrel|both"; exit 2 ;;
esac
dep=""
[ -n "$GSC_TEXT_JOB" ] && dep="$GSC_TEXT_JOB"
[ -n "$CRREL_TEXT_JOB" ] && dep="${dep:+$dep:}$CRREL_TEXT_JOB"
[ -n "$dep" ] && echo "screening (submit by hand when you want it):  sbatch -J psdb_screen_ft --dependency=afterok:$dep,singleton hpc/jobs/screen_fulltext.sbatch" >&2
