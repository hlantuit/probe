#!/bin/bash
#SBATCH -J psdb_archive
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 08:00:00
#SBATCH -c 4
#SBATCH --mem=8G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Archive tier: one tar per completed source (+ sha256, file count, bytes) and a dated database copy, written to
# the project space. Large files only; the tape copy follows once the tape allocation is mounted.
source /path/to/psdb/hpc/common.sh
ARCH=/isibhv/projects-noreplica/p_arcticcoast/psdb
if ! mkdir -p "$ARCH" 2>/dev/null || [ ! -w "$ARCH" ]; then
  echo "ARCHIVE TIER NOT WRITABLE FROM THIS NODE ($ARCH): run from a login node"; exit 5
fi
D=$(date +%F)
MAN="$ARCH/manifest_$D.csv"
echo "archive,source_path,files,bytes,sha256" > "$MAN"
for p in harvest_databases/raw harvest_catalogues/data harvest_catalogues/snowball harvest_icop/pdf harvest_icop/text \
         harvest_literature/data harvest_ipa_reports/raw harvest_grey_ru/data; do
  src="$DATA/data/$p"; [ -d "$src" ] || continue
  name="$(echo "$p" | tr / _)_$D.tar"
  tar -cf "$ARCH/$name" -C "$DATA/data" "$p"
  echo "$name,$p,$(find "$src" -type f | wc -l),$(du -sb "$src" | cut -f1),$(sha256sum "$ARCH/$name" | cut -d' ' -f1)" >> "$MAN"
done
if [ -d "$DATA/pdf/lit" ]; then
  tar -cf "$ARCH/pdf_lit_$D.tar" -C "$DATA/pdf" lit
  echo "pdf_lit_$D.tar,pdf/lit,$(find "$DATA/pdf/lit" -type f | wc -l),$(du -sb "$DATA/pdf/lit" | cut -f1),$(sha256sum "$ARCH/pdf_lit_$D.tar" | cut -d' ' -f1)" >> "$MAN"
fi
if [ -f "$PSDB/db/psdb.gpkg" ]; then
  mkdir -p "$ARCH/db" && cp "$PSDB/db/psdb.gpkg" "$ARCH/db/psdb_$D.gpkg"
  echo "db/psdb_$D.gpkg,db/psdb.gpkg,1,$(stat -c %s "$PSDB/db/psdb.gpkg"),$(sha256sum "$ARCH/db/psdb_$D.gpkg" | cut -d' ' -f1)" >> "$MAN"
fi
cp "$MAN" "$PSDB/hpc/out/"
column -s, -t "$MAN"; df -h "$ARCH" | tail -1
