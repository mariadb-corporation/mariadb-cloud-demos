# MariaDB Exa Cloud HTAP demo (TPC-H)

This repository is an HTAP demo: transactional writes and TPC-H analytics on one MariaDB Cloud service that has MariaDB Exa attached. It runs the TPC-H queries and compares two ports of the same service:

- Port 3306: MariaDB (InnoDB), read-write.
- Port 3310: smart router. It runs each query on MariaDB or on Exa, using the engine it measured as faster for that query shape.

Writes go to MariaDB. MaxScale CDC replicates them from the binlog into Exa. Port 3311 connects to Exa directly and is read only; the scripts use it only to check replication.

It measures three things:

- Performance: query times on each port.
- Correctness: the results on both ports match.
- Freshness: how long a write takes to be visible in Exa.

![Demo recording](docs/demo.gif)

The same recording is in [docs/demo.mp4](docs/demo.mp4).

## Requirements

- A MariaDB Cloud provisioned service with MariaDB Exa enabled.
  - No account yet: [create a MariaDB Cloud account](https://cloud.mariadb.com) (Google, GitHub, LinkedIn or email; no credit card to start) and launch a service from the portal.
  - Exa needs the PowerPlus tier. New organizations start on Foundation. To move up, ask in the Cloud Portal or contact your MariaDB account representative; see [service tiers](https://mariadb.com/docs/mariadb-cloud/service-tiers) and [pricing](https://mariadb.com/pricing/cloud/). Then ask for Exa to be enabled on your service.
- The public IP address of the machine that runs the scripts in the service's IP allowlist.
- On that machine: the `mariadb` command-line client, Python 3.9 or later, git, make and a C compiler (to build the TPC-H data generator).
- About 2 GB of free disk for scale factor 1.

Tested on macOS (arm64) with the MariaDB 12.3.2 client and Python 3.14.

## Quick start

### 0. Clone the repository

Skip this if you already have it:

```bash
git clone https://github.com/mariadb-corporation/mariadb-cloud-demos.git
cd mariadb-cloud-demos
```

### 1. Set up

```bash
cd mariadb-exa-tpch
cp exa.cnf.example exa.cnf
chmod 600 exa.cnf
```

Fill in host, user and password in `exa.cnf`. Every script reads it with `--defaults-extra-file`, so the password is never on a command line.

```ini
[client]
host=
user=
password=
```

### 2. Run everything in one command

```bash
python3 scripts/run_all.py            # scale factor 1
```

It checks that it can reach ports 3306, 3310 and 3311 before it does anything else, then generates the data, loads it, runs every query on both ports, compares the results and runs the demo, and ends with a summary.

- `--sf N` picks another scale factor. Generated data is kept per scale factor in `data/sf-<SF>/` and reused on later runs, so a scale factor is generated only once.
- `--quick` uses scale factor 0.05 (about 90 seconds); it is meant for a functional test, not for timings.
- If `tpch` already holds data that does not match the scale factor, it stops. `--reload` drops `tpch` on 3306 and loads again; it asks first unless you also pass `--yes`. It refuses if the database holds tables other than the TPC-H ones, and `--yes` does not override that.

For the numbers this produces, see [Reference results](#reference-results).

### Optional: run the steps separately

1. Generate the data. Scale factor 1 is 1.1 GB and took 18 s on the test laptop. Set `SF` for another scale factor.

   ```bash
   scripts/gen-data.sh
   ```

2. Create the schema in database `tpch`, load it through port 3306 and wait until Exa has every row. At scale factor 1 from a laptop this took 226 s for the load, and Exa had all rows 24 s after the load ended.

   ```bash
   scripts/load.sh
   ```

3. Optional, about 3 minutes at scale factor 1: run every query once on 3306 and twice on 3310 and compare the results. Step 5 of the demo shows these 3306 times next to its 3310 times.

   ```bash
   python3 scripts/run_queries.py 3306 1
   python3 scripts/run_queries.py 3310 2
   python3 scripts/compare.py 3306 3310
   ```

   `run_queries.py` also compares every run after the first with run 1 as it finishes (the `same_as_run1` column of `timings.tsv`). A run that matches leaves no file; one that differs is saved as `qNN.<port>.rN.tsv` in the same folder, so you can diff it against `qNN.<port>.tsv`.

   Results go to `results/sf-<SF>/` (git ignored). `<SF>` is read from the data in the database, from the row count of `orders` (1,500,000 per unit of scale factor), so the folder always matches what was tested. `--sf N` only states it, and the script stops if the data has another scale factor. `compare.py` and `analyze.py` read the folder that changed last unless you pass `--sf`.

4. Run the demo, about 2 minutes.

   ```bash
   python3 scripts/demo.py
   ```

5. Optional: watch the smart router learn over several passes of the 22 queries (needs step 3 for the 3306 column), and measure how fresh the data in Exa is, that is how long a committed write on 3306 takes to show up on 3311.

   ```bash
   python3 scripts/learn.py 3
   python3 scripts/analyze.py
   python3 scripts/freshness.py -n 20
   ```

   `freshness.py` inserts, updates and deletes a marker row (`l_orderkey = 0`) and reports p50, p95 and max lag per operation. The lag it prints includes up to one poll interval (`--interval`, default 0.05 s) and one 3311 round trip, so it is an upper bound of the CDC delay. The script prints the idle round trip next to the result. It only touches rows with `l_orderkey = 0`.

Environment variables:

- `EXA_CNF`: path of the client option file, default `exa.cnf`.
- `DB`: database, default `tpch`.
- `SF`: scale factor for `gen-data.sh`, default 1.
- `CHUNK_ROWS`: rows per load transaction, default 100000.

## What the demo does

1. Counts the lineitem rows through port 3310.
2. Runs TPC-H Q1 (pricing summary report, a scan and aggregation of lineitem) on 3306 and on 3310, and compares results and times.
3. The same for Q9 (product type profit, a join of 6 tables).
4. Inserts one lineitem row with `l_returnflag = 'X'` through 3306, polls Exa through 3311 until the row is there, and runs Q1 on 3310, which now returns a group `X D`. It then deletes the row and waits until Exa no longer has it.
5. Runs all 22 queries on 3310, next to the 3306 times from step 3 of the separate steps when present.

Times are the per-statement times the `mariadb` client prints with `-vvv`. Each script call opens a new TLS connection, which is not included in these times.

To record it yourself:

```bash
# asciinema 3
asciinema rec --window-size 100x40 -c "python3 scripts/demo.py" demo.cast

# or, asciinema 2 (for example the EPEL package)
asciinema rec --cols 100 --rows 40 -c "python3 scripts/demo.py" demo.cast
```

## Reference results

Scale factor 1, measured on 2026-12-08 with `run_queries.py` and `compare.py`. Service: MariaDB Cloud provisioned service with Exa. Client: a laptop over the internet. Times are in seconds. All 22 results were the same on both ports (numbers compared to 2 decimals).

| Query | MariaDB Server (3306) | Exa (3310) run 1 | Exa (3310) run 2 | Speedup (run 2) |
|---|---:|---:|---:|---:|
| q01 | 22.74 | 0.56 | 0.30 | 75x |
| q02 | 5.92 | 0.22 | 0.13 | 44x |
| q03 | 11.51 | 0.32 | 0.14 | 85x |
| q04 | 0.32 | 0.15 | 0.09 | 3.6x |
| q05 | 1.05 | 0.15 | 0.11 | 9.6x |
| q06 | 1.20 | 0.07 | 0.07 | 18x |
| q07 | 2.01 | 0.17 | 0.10 | 20x |
| q08 | 2.01 | 0.18 | 0.10 | 20x |
| q09 | 23.07 | 0.17 | 0.15 | 156x |
| q10 | 1.14 | 0.19 | 0.14 | 8.1x |
| q11 | 0.21 | 0.16 | 0.13 | 1.6x |
| q12 | 3.73 | 0.11 | 0.11 | 34x |
| q13 | 3.38 | 0.21 | 0.19 | 18x |
| q14 | 0.33 | 0.13 | 0.09 | 3.8x |
| q15 | 1.08 | 0.10 | 0.10 | 10x |
| q16 | 0.76 | 0.51 | 0.37 | 2.0x |
| q17 | 0.14 | 0.09 | 0.09 | 1.5x |
| q18 | 3.38 | 0.35 | 0.38 | 8.9x |
| q19 | 0.22 | 0.10 | 0.09 | 2.6x |
| q20 | 0.73 | 0.34 | 0.32 | 2.3x |
| q21 | 67.80 | 0.16 | 0.16 | 413x |
| q22 | 0.17 | 0.09 | 0.09 | 1.9x |
| total | 152.9 | 4.5 | 3.5 | 44x |

Every query was faster on 3310 run 2. Q17 (0.14 s on 3306, 0.09 s on 3310) and Q11 (0.21 s and 0.13 s) were the closest, at 1.5x and 1.6x.

Smart router behavior seen with `learn.py` on a service measured on 2026-12-03, 4 passes over the 22 queries:

- Pass 1: the router ran every query on both engines. MariaDB read between 9.6k and 585k rows per query, far fewer than a full execution, which indicates the router stopped MariaDB once Exa had answered. The client saw Exa's time.
- Pass 2, about 70 s later: MariaDB read no more rows than its idle noise, so only Exa ran the queries.
- Pass 3, about 140 s after pass 1: the router ran both engines again. Pass 4 used Exa only. In this test the router re-measured somewhere between 70 and 140 s after a decision.
- Queries that differ only in literal values (for example another date in Q6) went to Exa without a new race.

## Notes

- Port 3311 ignores the database named at connect time, so the scripts start every session with `USE tpch`. Do not write through port 3311.
- `load.sh` loads in transactions of 100,000 rows, because one very large transaction can break CDC into Exa. A future release will resolve this issue. Every table has a primary key.
- `queries/q15.sql` uses a derived table, and it ran on Exa through port 3310 in 0.10 s (table above). In an earlier test, on 2026-12-03, a version of Q15 written with a CTE (`WITH revenue0 AS (...)`) always ran fully on MariaDB through port 3310 (1.65 s) with the same result; the CTE version was not re-tested on 2026-12-08.
- The times in the tables are the client's per-statement times. A query on 3310 that takes 0.1 s is mostly the round trip to the service, so a client in the same cloud region as the service will see lower wall times.
- For scale factor 10 or more, run the scripts from a VM in the same cloud region as the service. Scale factor 10 is about 11 GB of data, far more than a typical InnoDB buffer pool, so expect much longer 3306 times.
- The queries are derived from TPC-H. These results are not comparable to published TPC-H results.
- The data generator is [electrum/tpch-dbgen](https://github.com/electrum/tpch-dbgen); `gen-data.sh` clones and builds it under `data/`.

## Cleanup

Drop the database on the service. `DROP DATABASE` replicates through CDC, so Exa drops it too:

```bash
mariadb --defaults-extra-file=exa.cnf -P 3306 -e "DROP DATABASE tpch"
```

Free the disk on this machine. Everything below is git ignored and can be generated again:

```bash
rm -rf data/sf-* data/chunks results
```

`data/tpch-dbgen` is only the generator source and build; keep it to avoid cloning and compiling it again.

In a test at scale factor 0.05 the schema was gone from Exa about 1 s after the drop, and a fresh `load.sh` afterwards loaded and matched on all 22 queries. It was not tested at larger scale factors or during a load. `freshness.py` leaves no rows behind, so it needs no cleanup.

## Files

| Path | Purpose |
|---|---|
| `exa.cnf.example` | Template for the client option file |
| `sql/schema.sql` | TPC-H tables with primary keys and indexes |
| `queries/q01.sql` to `queries/q22.sql` | The 22 queries |
| `scripts/run_all.py` | Preflight, data, load, baseline, compare and demo in one run |
| `scripts/gen-data.sh` | Builds dbgen and writes `data/*.tbl` |
| `scripts/load.sh` | Creates the schema, loads through 3306, waits for Exa |
| `scripts/demo.py` | The demo |
| `scripts/run_queries.py` | Runs the queries on one port; writes `timings.tsv` and result files to `results/sf-<SF>/` |
| `data/`, `results/` | Generated TPC-H data and per-scale-factor results (git ignored) |
| `docs/` | The demo recording (`demo.gif`, `demo.mp4`, `demo.cast`) |
| `scripts/common.py` | Shared helpers: scale factor detection and the results folder |
| `scripts/freshness.py` | Write-to-visible lag in Exa (insert, update, delete), optionally under query load |
| `scripts/compare.py` | Compares result files of two ports |
| `scripts/learn.py`, `scripts/analyze.py` | Smart router passes with a race signal from MariaDB status counters |
