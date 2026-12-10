#!/usr/bin/env bash
# Creates the TPC-H schema in database DB through port 3306, loads data/*.tbl in chunks of CHUNK_ROWS rows
# (one transaction each, since one very large transaction can break CDC into Exa), then waits until
# Exa (port 3311) has the same row count for every table.
set -u
# Output layout: on its own this script prints top-level headings. run_all.py sets NESTED=1 so the same lines
# appear as sub-steps under its own "=== [n/6]" heading.
if [[ -n ${NESTED:-} ]]; then H="    --- "; D="        <<< "; E="    "; else H="=== "; D="    <<< "; E=""; fi
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CNF=${EXA_CNF:-$ROOT/exa.cnf}
DB=${DB:-tpch}
DATA=${DATA:-$ROOT/data}
WORK=$DATA/chunks
CHUNK_ROWS=${CHUNK_ROWS:-100000}
CDC_WAIT_MAX=${CDC_WAIT_MAX:-1800}
TABLES=(region nation supplier customer part partsupp orders lineitem)

ts() { date -u +%H:%M:%S; }
my() { mariadb --defaults-extra-file="$CNF" -P "$@"; }
q() { my "$1" -N -s -e "USE $DB; $2" 2>&1; }
rows() { wc -l < "$DATA/$1.tbl" | tr -d ' '; }

[[ -f $CNF ]] || { echo "${E}!!! client option file not found: $CNF (copy exa.cnf.example to exa.cnf)"; exit 1; }
for t in "${TABLES[@]}"; do
  [[ -f $DATA/$t.tbl ]] || { echo "${E}!!! $DATA/$t.tbl not found; run scripts/gen-data.sh first"; exit 1; }
done

echo "${H}[1/3] Schema in database $DB (port 3306)"
my 3306 -e "CREATE DATABASE IF NOT EXISTS $DB CHARACTER SET utf8mb4" || exit 1
# Every table gets a comment with the scale factor and the load time; run_all.py --reload shows it when it asks.
SF_LOADED=$(awk -v n="$(rows orders)" 'BEGIN { printf "%g", n / 1500000 }')
MARK="mariadb-exa-tpch sf=$SF_LOADED loaded=$(date -u +%Y-%m-%dT%H:%MZ)"
sed "s/) ENGINE=InnoDB;/) ENGINE=InnoDB COMMENT='$MARK';/" "$ROOT/sql/schema.sql" | my 3306 -D "$DB" || exit 1
n=$(q 3306 "SELECT COUNT(*) FROM lineitem")
[[ $n == 0 ]] || { echo "${E}!!! $DB.lineitem is not empty ($n); drop database $DB on port 3306 to reload"; exit 1; }
echo "${D}tables created"

echo "${H}[2/3] Load into MariaDB (port 3306), $CHUNK_ROWS rows per transaction"
mkdir -p "$WORK"
load_start=$SECONDS
for t in "${TABLES[@]}"; do
  rm -f "$WORK/$t".part.*
  split -l "$CHUNK_ROWS" -a 4 "$DATA/$t.tbl" "$WORK/$t.part."
  sql="USE $DB;"
  n=0
  for f in "$WORK/$t".part.*; do
    # dbgen ends every line with the field separator.
    sql+="LOAD DATA LOCAL INFILE '$f' INTO TABLE $t FIELDS TERMINATED BY '|' LINES TERMINATED BY '|\n';"
    n=$((n + 1))
  done
  s=$SECONDS
  if ! out=$(my 3306 --local-infile=1 -e "$sql" 2>&1); then
    echo "${E}!!! $t load error: $out"; exit 1
  fi
  echo "${D}$(ts) $t rows=$(rows "$t") chunks=$n load=$((SECONDS - s))s"
  rm -f "$WORK/$t".part.*
done
load_end=$SECONDS
echo "${D}loaded in $((load_end - load_start))s"
for t in "${TABLES[@]}"; do
  got=$(q 3306 "SELECT COUNT(*) FROM $t")
  [[ $got == "$(rows "$t")" ]] || { echo "${E}!!! $t on 3306 has $got rows, expected $(rows "$t")"; exit 1; }
done

echo "${H}[3/3] Wait for CDC into Exa (port 3311)"
for t in "${TABLES[@]}"; do
  want=$(rows "$t")
  while :; do
    got=$(q 3311 "SELECT COUNT(*) FROM $t")
    if [[ $got == "$want" ]]; then
      echo "${D}$(ts) $t complete in Exa, $((SECONDS - load_end))s after the load ended"; break
    fi
    if (( SECONDS - load_end > CDC_WAIT_MAX )); then
      echo "${E}!!! Exa $t has $got of $want rows after ${CDC_WAIT_MAX}s"; exit 1
    fi
    sleep 10
  done
done
