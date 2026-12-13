#!/bin/bash
# The release after a final rebuild: per-source comparison with the rebuild's own snapshot, the release and its products, the
# figure bundle of the products, and the supplement. Usage: sbatch ... --wrap "bash hpc/jobs/release_after_rebuild.sh 20261029"
set -euo pipefail
source hpc/common.sh
cd "$PSDB"
TAG=${1:?release date tag, e.g. 20261029}
REL=$DATA/release/probe_$TAG
SNAP=$(ls -t _snapshots/db_before_rebuild_*.gpkg | head -1)
echo "== per-source diff against $SNAP"
$PY hpc/audit/per_source_diff.py --old "$SNAP" --min 5
if [ -d "$REL" ]; then rm -rf "${REL}_prev"; mv "$REL" "${REL}_prev"; fi
echo "== release"
$PY release/build_release.py --out "$REL"
echo "== products"
$PY release/build_products.py --release "$REL" --cells $DATA/release/cell_permafrost_1x2.csv
echo "== products for validation and modelling"
$PY release/build_products_extra.py --release "$REL"
echo "== supplement"
$PY release/build_supplement.py --release "$REL" --verif $DATA/tmp_supplement/verif
rm -rf "${REL}_prev"                     # export_products.py takes the last probe_2*/products in sort order
du -sh "$REL" "${REL}_supplement"
echo RELEASE_DONE
