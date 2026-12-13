#!/bin/bash
# test of the critique fixes (2026-11-04) on a corrected copy of the database: vocabulary reload, release, products. Not the live db.
set -euo pipefail
source hpc/common.sh
cd "$PSDB"
T=$DATA/tmp_corr_test
$PY -B -c "import sys, sqlite3; sys.path.insert(0, 'schema'); from gidb import loader; c = sqlite3.connect('$T/psdb.gpkg'); loader.load_vocab(c); c.commit(); print('vocab reloaded')"
rm -rf $T/release_test
$PY -B release/build_release.py --db $T/psdb.gpkg --out $T/release_test --no-gpkg
$PY -B release/build_products.py --release $T/release_test --cells $DATA/release/cell_permafrost_1x2.csv
echo TEST_DONE
