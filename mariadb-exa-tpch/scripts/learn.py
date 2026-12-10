#!/usr/bin/env python3
"""Observe smart-router (port 3310) learning across passes of the TPC-H queries.

Around every 3310 query, reads the MariaDB node's summed Handler_read_* status counters through port 3306.
A large delta means MariaDB also executed the query (the router raced both engines); a delta near the
idle noise means only Exa ran it. Assumes a single MariaDB node and no other workload on it.
Usage: learn.py PASSES [--sf SF]   (writes to results/sf-<SF>/; SF is detected from the data unless given)
"""
import argparse, subprocess, time
from common import CNF, results_dir, resolve_sf
from run_queries import QDIR, run


def rows_read():
  p = subprocess.run(["mariadb", f"--defaults-extra-file={CNF}", "-P", "3306", "-N", "-B", "-e",
                      "SELECT SUM(VARIABLE_VALUE) FROM information_schema.GLOBAL_STATUS WHERE VARIABLE_NAME LIKE 'HANDLER\\_READ\\_%'"],
                     capture_output=True, text=True)
  try:
    return int(float(p.stdout.split()[-1]))
  except (IndexError, ValueError):
    raise SystemExit(f"cannot read Handler_read_* counters on port 3306: {p.stderr.strip()}")


def main():
  ap = argparse.ArgumentParser()
  ap.add_argument("passes", type=int)
  ap.add_argument("--sf")
  a = ap.parse_args()
  out = results_dir(resolve_sf(a.sf))
  out.mkdir(parents=True, exist_ok=True)
  log = out / "learn.tsv"
  if not log.exists():
    log.write_text("utc\tpass\tquery\tserver_s\twall_s\tmariadb_rows_read\trows\tstatus\n")

  noise = []
  for _ in range(3):
    r0 = rows_read(); r1 = rows_read(); noise.append(r1 - r0)
  print(f"idle rows_read deltas: {noise}", flush=True)

  for n in range(1, a.passes + 1):
    for qf in sorted(QDIR.glob("q*.sql")):
      r0 = rows_read()
      secs, rows, err, wall = run("3310", qf.read_text().strip())
      delta = rows_read() - r0
      status = "ok" if err is None else err[:100]
      (out / f"{qf.stem}.3310.p{n}.tsv").write_text("\n".join(rows) + "\n")
      with log.open("a") as f:
        f.write(f"{time.strftime('%H:%M:%S', time.gmtime())}\t{n}\t{qf.stem}\t{secs}\t{wall:.3f}\t{delta}\t{len(rows)}\t{status}\n")
      print(f"pass={n} {qf.stem} server={secs} mariadb_rows_read={delta} rows={len(rows)} {'' if status == 'ok' else status}", flush=True)


if __name__ == "__main__":
  main()
