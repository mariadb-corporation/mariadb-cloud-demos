#!/usr/bin/env python3
"""Terminal demo, about 2 to 3 minutes at SF1: the same TPC-H SQL on port 3306 (MariaDB) and on port 3310
(smart router with Exa), then a write on 3306 that the analytics on 3310 see shortly after.

Usage: demo.py [--sf SF]
If results/sf-<SF>/ (SF is detected from the data unless given) holds a 3306 pass from run_queries.py, step 5 shows those
3306 times and compares results with them. Step 4 inserts one lineitem row (l_orderkey 0) and deletes it again.
"""
import csv, pathlib, subprocess, sys, threading, time
from compare import norm
from common import results_dir, resolve_sf
from run_queries import CNF, DB, QDIR, ROOT, run

DEMO_ROW = ("0, 1, 1, 1, 1, 100.00, 0, 0, 'X', 'D', '1998-01-01', '1998-01-01', '1998-01-01', "
            "'DELIVER IN PERSON', 'AIR', 'exa demo row'")
Q1_COLS = (["l_returnflag", "l_linestatus", "sum_qty", "count_order"], [0, 1, 2, 9])
Q9_COLS = (["nation", "o_year", "sum_profit"], [0, 1, 2])


def say(s="", wait=0):
  print(s, flush=True)
  time.sleep(wait)


def query(port, q, live=False):
  """Runs queries/<q>.sql on port; with live, prints the elapsed seconds while it runs."""
  body = (QDIR / f"{q}.sql").read_text().strip()
  if not live:
    return run(port, body)
  done, t0 = threading.Event(), time.time()

  def tick():
    while not done.wait(1):
      print(f"\r        ... {time.time() - t0:.0f} s", end="", flush=True)

  th = threading.Thread(target=tick)
  th.start()
  try:
    return run(port, body)
  finally:
    done.set()
    th.join()
    print("\r" + " " * 30 + "\r", end="", flush=True)


def ok(res, what):
  secs, rows, err, _ = res
  if err:
    raise SystemExit(f"!!! {what} failed: {err}")
  return secs, rows


def ratio(m, e):
  r = m / max(e, 0.001)
  return f"{r:.1f}x" if r < 10 else f"{r:.0f}x"


def verdict(a, b):
  a, b = [norm(l) for l in a], [norm(l) for l in b]
  if a == b:
    return "same"
  return "same rows, different order" if sorted(a) == sorted(b) else "DIFFERENT"


def table(spec, rows, indent):
  header, cols = spec
  data = [header] + [[r.split("\t")[i] for i in cols] for r in rows]
  w = [max(len(x[i]) for x in data) for i in range(len(cols))]
  for x in data:
    say(" " * indent + "  ".join(v.ljust(w[i]) for i, v in enumerate(x)).rstrip())


class ExaPoller:
  """One open session on port 3311 (Exa direct, read only) that counts the demo row."""

  def __init__(self):
    self.p = subprocess.Popen(["mariadb", f"--defaults-extra-file={CNF}", "-P", "3311", "-N", "-B", "-n"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    first = self.ask(f"USE {DB}; SELECT 1;")
    if first != "1":
      raise SystemExit(f"!!! port 3311 session failed: {first}")

  def ask(self, sql):
    self.p.stdin.write(sql + "\n")
    self.p.stdin.flush()
    return self.p.stdout.readline().strip()

  def wait_for(self, want, limit=120):
    t0, polls = time.time(), 0
    while time.time() - t0 < limit:
      polls += 1
      if self.ask("SELECT COUNT(*) FROM lineitem WHERE l_orderkey = 0;") == want:
        return f"{time.time() - t0:.1f} s, poll {polls}"
      time.sleep(0.1)
    return None

  def close(self):
    self.p.stdin.close()
    self.p.wait()


def head_to_head(step, q, title, spec, show):
  say(f"=== [{step}/5] {title}")
  say("    --- port 3306  MariaDB")
  say(f"        >>> queries/{q}.sql")
  m, mrows = ok(query(3306, q, live=True), f"{q} on 3306")
  say(f"        <<< {len(mrows)} rows in {m:.2f} s", 1)
  say("    --- port 3310  smart router")
  say(f"        >>> queries/{q}.sql")
  e, erows = ok(query(3310, q), f"{q} on 3310")
  say(f"        <<< {len(erows)} rows in {e:.2f} s")
  say(f"        <<< result vs 3306: {verdict(mrows, erows)}; {ratio(m, e)} faster on 3310", 1)
  table(spec, erows[:show], 12)
  if len(erows) > show:
    say(f"            ({len(erows) - show} more rows)")
  say(wait=3)


def fresh_write():
  say("=== [4/5] Write on 3306, analytics on 3310")
  exa = ExaPoller()
  inserted = False
  try:
    say("    >>> INSERT one lineitem row with l_returnflag 'X', l_linestatus 'D'  (port 3306)")
    secs, _ = ok(run(3306, f"INSERT INTO lineitem VALUES ({DEMO_ROW})"), "insert")
    inserted = True
    say(f"    <<< committed in {secs:.2f} s")
    say("    >>> poll Exa for the row  (port 3311, read only)")
    lag = exa.wait_for("1")
    say(f"    <<< visible in Exa after the INSERT returned ({lag})" if lag is not None
        else "    !!! row not visible in Exa after 120 s")
    say("    >>> queries/q01.sql  (port 3310)")
    e, rows = ok(query(3310, "q01"), "q01 on 3310")
    new = any(r.split("\t")[0] == "X" for r in rows)
    say(f"    <<< {len(rows)} rows in {e:.2f} s; new group X D {'present' if new else 'NOT present'}", 1)
    table(Q1_COLS, rows, 8)
  finally:
    if inserted:
      say("    >>> DELETE the demo row  (port 3306)")
      ok(run(3306, "DELETE FROM lineitem WHERE l_orderkey = 0"), "delete")
      lag = exa.wait_for("0")
      say(f"    <<< gone from Exa after the DELETE returned ({lag})" if lag is not None
          else "    !!! demo row still in Exa after 120 s")
    exa.close()
  say(wait=3)


def all_queries(refdir):
  ref = {}
  tf = refdir / "timings.tsv"
  if tf.exists():
    for r in csv.DictReader(open(tf), delimiter="\t"):
      if r["port"] == "3306" and r["run"] == "1" and r["status"] == "ok":
        ref[r["query"]] = float(r["server_s"])
  say("=== [5/5] All 22 TPC-H queries on port 3310")
  say("    times in seconds")
  say(f"    {'query':<6}{'Exa (3310)':>12}{'MariaDB Server (3306)':>23}{'speedup':>10}   Results match")
  te = tm = 0.0
  same = both = 0
  for qf in sorted(QDIR.glob("q*.sql")):
    q = qf.stem
    e, rows, err, _ = query(3310, q)
    if err:
      say(f"    !!! {q} failed: {err}")
      continue
    m = ref.get(q)
    v = "-"
    mf = refdir / f"{q}.3306.tsv"
    if mf.exists():
      r = verdict([l for l in mf.read_text().splitlines() if l.strip()], rows)
      same += r != "DIFFERENT"
      v = {"same": "yes", "same rows, different order": "yes (row order differs)"}.get(r, "NO")
    if m:
      te += e; tm += m; both += 1
    say(f"    {q:<6}{e:>12.2f}{m:>23.2f}{ratio(m, e):>10}   {v}" if m else f"    {q:<6}{e:>12.2f}{'-':>23}{'-':>10}   {v}")
  if both:
    say(f"    {'total':<6}{te:>12.2f}{tm:>23.2f}{ratio(tm, te):>10}   {same} of {both} match")
    say(f"    !!! 3306 column read from {tf.relative_to(ROOT) if tf.is_relative_to(ROOT) else tf}")
  else:
    say("    !!! no 3306 pass found; run scripts/run_queries.py 3306 1 to fill the 3306 column")


def main():
  sf = sys.argv[sys.argv.index("--sf") + 1] if "--sf" in sys.argv[1:-1] else None
  refdir = results_dir(resolve_sf(sf))
  t0 = time.time()
  say("=== [1/5] Setup")
  say(f"    MariaDB Cloud service with MariaDB Exa, database {DB}, TPC-H data")
  say("    Port 3306: MariaDB (InnoDB), read-write")
  say("    Port 3310: smart router; sends each query to MariaDB or Exa, whichever it measured faster")
  say("    Writes go to MariaDB; MaxScale CDC replicates them into Exa")
  say("    Times are per-statement times from the mariadb client; the TLS connect is excluded")
  ok(run(3306, "DELETE FROM lineitem WHERE l_orderkey = 0"), "cleanup of an earlier demo row")
  say("    >>> SELECT COUNT(*) FROM lineitem  (port 3310)")
  secs, rows = ok(run(3310, "SELECT COUNT(*) FROM lineitem"), "count")
  say(f"    <<< {int(rows[0]):,} rows in {secs:.2f} s")
  say(wait=3)
  head_to_head(2, "q01", "TPC-H Q1 pricing summary report: scan and aggregate lineitem", Q1_COLS, 4)
  head_to_head(3, "q09", "TPC-H Q9 product type profit: join of 6 tables", Q9_COLS, 3)
  fresh_write()
  all_queries(refdir)
  say(f"<<< demo finished in {time.time() - t0:.0f} s")


if __name__ == "__main__":
  main()
