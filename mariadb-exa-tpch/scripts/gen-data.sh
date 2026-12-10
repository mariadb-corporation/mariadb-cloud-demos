#!/usr/bin/env bash
# Builds the TPC-H data generator (electrum/tpch-dbgen) and writes scale factor SF tables to data/*.tbl.
set -euo pipefail
# Output layout: on its own this script prints top-level headings. run_all.py sets NESTED=1 so the same lines
# appear as sub-steps under its own "=== [n/6]" heading.
if [[ -n ${NESTED:-} ]]; then H="    --- "; D="        <<< "; E="    "; else H="=== "; D="    <<< "; E=""; fi
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SF=${SF:-1}
DBGEN_REPO=${DBGEN_REPO:-https://github.com/electrum/tpch-dbgen.git}
DATA=${DATA:-$ROOT/data}
GEN=${GEN:-$ROOT/data/tpch-dbgen}
mkdir -p "$DATA"

echo "${H}[1/2] Build dbgen"
[[ -d $GEN ]] || git clone -q "$DBGEN_REPO" "$GEN"
make -C "$GEN" dbgen > "$DATA/dbgen-build.log" 2>&1 || { cat "$DATA/dbgen-build.log"; exit 1; }
echo "${D}data/tpch-dbgen/dbgen"

echo "${H}[2/2] Generate scale factor $SF"
(cd "$GEN" && ./dbgen -q -f -s "$SF")
mv "$GEN"/*.tbl "$DATA"/
for f in "$DATA"/*.tbl; do
  echo "${D}${f#$ROOT/}  $(wc -l < "$f" | tr -d ' ') rows  $(du -h "$f" | cut -f1)"
done
