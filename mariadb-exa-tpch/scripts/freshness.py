#!/usr/bin/env python3
"""Measures how long a committed write on port 3306 takes to become visible in Exa (port 3311, read only).

Usage: freshness.py [-n ROUNDS] [--interval SEC] [--timeout SEC] [--background q01,q09] [--bg-port 3310] [--csv FILE]

Each round writes one marker row in lineitem (l_orderkey 0, l_linenumber = round number) with an INSERT, an UPDATE
and a DELETE on 3306, one at a time, and after each one polls Exa on 3311 until that change is visible.
Lag is the time from the moment the writer's statement returned (the commit is done) to the moment the poll
that saw the change returned. The marker rows are removed at the start and at the end.

Reading the numbers:
- Lag is an upper bound on the true CDC delay. It includes up to one poll interval and one 3311 round trip.
  The script prints both: the idle round trip of a poll, and the interval. From a laptop the round trip alone
  is about 0.16 s, so lags of that size mean "as fast as this client can see".
- With --background, the listed queries run in a loop through --bg-port (default 3310) from a second thread while
  the rounds are measured, so you see the lag under analytic load and not only idle.
- Run it from a machine near the service to shrink the floor. It does not touch any rows other than l_orderkey 0.

Environment: EXA_CNF (client option file, default exa.cnf in the repo root), DB (default tpch).
"""
import argparse, statistics, subprocess, sys, threading, time
from run_queries import CNF, DB, QDIR, run

ORDERKEY = 0


class Session:
  """One long-lived mariadb client session; each statement writes exactly one line back."""

  def __init__(self, port, name):
    self.name = name
    self.p = subprocess.Popen(["mariadb", f"--defaults-extra-file={CNF}", "-P", str(port), "-N", "-B", "-n"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    # Port 3311 ignores the database given at connect time, so every session starts with USE.
    if self.ask(f"USE {DB}; SELECT 'ok';") != "ok":
      raise SystemExit(f"!!! {name}: session on port {port} failed")

  def ask(self, sql):
    if self.p.poll() is not None:
      raise SystemExit(f"!!! {self.name}: client exited")
    # The client executes a statement only once it sees the terminator.
    self.p.stdin.write(sql.rstrip().rstrip(";") + ";\n")
    self.p.stdin.flush()
    return self.p.stdout.readline().strip()

  def write(self, sql):
    out = self.ask(sql + "; SELECT 'ok';")
    if out != "ok":
      raise SystemExit(f"!!! {self.name}: {out or 'no answer'} for: {sql}")

  def close(self):
    try:
      self.p.stdin.close()
    except OSError:
      pass
    self.p.wait()


def same(a, b):
  try:
    return abs(float(a) - float(b)) < 0.005
  except ValueError:
    return a == b


def wait_for(poller, sql, want, interval, timeout):
  """Polls until the single value returned by sql equals want; returns (time it was seen, polls) or (None, polls)."""
  t0 = time.perf_counter()
  polls = 0
  while True:
    polls += 1
    got = poller.ask(sql)
    now = time.perf_counter()
    if same(got, want):
      return now, polls
    if now - t0 > timeout:
      return None, polls
    time.sleep(interval)


def pct(v, p):
  s = sorted(v)
  return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]


def summarize(name, lags, missed):
  note = f"   {missed} timed out" if missed else ""
  if not lags:
    print(f"    {name:<8}{'-':>8}{'-':>8}{'-':>8}{'-':>8}{0:>8}{note}")
    return
  print(f"    {name:<8}{min(lags):>8.2f}{statistics.median(lags):>8.2f}{pct(lags, 95):>8.2f}{max(lags):>8.2f}"
        f"{len(lags):>8}{note}")


def background(queries, port, stop, stats):
  bodies = [(q, (QDIR / f"{q}.sql").read_text().strip()) for q in queries]
  i = 0
  while not stop.is_set():
    q, body = bodies[i % len(bodies)]
    i += 1
    secs, _, err, _ = run(port, body)
    stats.append((q, secs, err))


def main():
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("-n", "--rounds", type=int, default=20)
  ap.add_argument("--interval", type=float, default=0.05, help="seconds between polls (default 0.05)")
  ap.add_argument("--timeout", type=float, default=120, help="give up on one change after this many seconds")
  ap.add_argument("--background", default="", help="comma separated queries to loop while measuring, e.g. q01,q09")
  ap.add_argument("--bg-port", type=int, default=3310)
  ap.add_argument("--csv", help="write one line per measured change to this file")
  a = ap.parse_args()

  writer = Session(3306, "writer 3306")
  poller = Session(3311, "poller 3311")
  key = f"l_orderkey = {ORDERKEY}"
  lags = {"insert": [], "update": [], "delete": []}
  missed = {k: 0 for k in lags}
  rows = []
  bg_stats, stop, th = [], threading.Event(), None
  try:
    writer.write(f"DELETE FROM lineitem WHERE {key}")
    if wait_for(poller, f"SELECT COUNT(*) FROM lineitem WHERE {key}", "0", a.interval, a.timeout)[0] is None:
      raise SystemExit("!!! marker rows from an earlier run are still in Exa after the cleanup")

    # Floor: what one poll costs when nothing is being waited for.
    rtt = []
    for _ in range(20):
      t = time.perf_counter()
      poller.ask("SELECT 1")
      rtt.append(time.perf_counter() - t)
    wrtt = []
    for _ in range(10):
      t = time.perf_counter()
      writer.ask("SELECT 1")
      wrtt.append(time.perf_counter() - t)

    if a.background:
      qs = [q.strip() for q in a.background.split(",") if q.strip()]
      for q in qs:
        if not (QDIR / f"{q}.sql").exists():
          raise SystemExit(f"!!! queries/{q}.sql not found")
      th = threading.Thread(target=background, args=(qs, a.bg_port, stop, bg_stats), daemon=True)
      th.start()
      time.sleep(2)

    print(f"=== Freshness: write on 3306, wait for it on 3311 (database {DB}, {a.rounds} rounds, poll every {a.interval} s)")
    print(f"    poll round trip on 3311 (idle): median {statistics.median(rtt):.3f} s, max {max(rtt):.3f} s; "
          f"3306 round trip: median {statistics.median(wrtt):.3f} s")
    if a.background:
      print(f"    background load: {a.background} in a loop on port {a.bg_port}")

    for n in range(1, a.rounds + 1):
      one = f"{key} AND l_linenumber = {n}"
      steps = [
        ("insert", f"INSERT INTO lineitem VALUES ({ORDERKEY}, 1, 1, {n}, 1.00, 100.00, 0, 0, 'X', 'D', '1998-01-01', "
                   f"'1998-01-01', '1998-01-01', 'DELIVER IN PERSON', 'AIR', 'freshness probe')",
         f"SELECT COUNT(*) FROM lineitem WHERE {one}", "1"),
        ("update", f"UPDATE lineitem SET l_quantity = 2.00 WHERE {one}",
         f"SELECT l_quantity FROM lineitem WHERE {one}", "2"),
        ("delete", f"DELETE FROM lineitem WHERE {one}",
         f"SELECT COUNT(*) FROM lineitem WHERE {one}", "0"),
      ]
      parts = []
      for op, wsql, psql, want in steps:
        writer.write(wsql)
        t_commit = time.perf_counter()
        t_seen, polls = wait_for(poller, psql, want, a.interval, a.timeout)
        if t_seen is None:
          missed[op] += 1
          parts.append(f"{op} timeout")
          rows.append((n, op, "", polls))
          continue
        lag = t_seen - t_commit
        lags[op].append(lag)
        rows.append((n, op, f"{lag:.3f}", polls))
        parts.append(f"{op} {lag:.2f}s ({polls})")
      print(f"    round {n:>3}: " + "  ".join(parts), flush=True)
  finally:
    if th:
      stop.set()
      th.join(timeout=1800)
    try:
      writer.write(f"DELETE FROM lineitem WHERE {key}")
    finally:
      writer.close()
      poller.close()

  print()
  print(f"    {'lag (s)':<8}{'min':>8}{'p50':>8}{'p95':>8}{'max':>8}{'n':>8}")
  for op in lags:
    summarize(op, lags[op], missed[op])
  allv = [v for op in lags for v in lags[op]]
  if allv:
    summarize("all", allv, sum(missed.values()))
  print(f"    Lag includes up to one poll interval ({a.interval} s) plus the poll round trip "
        f"(median {statistics.median(rtt):.2f} s); the true CDC delay is lower by about that much.")
  if bg_stats:
    ok = [sec for _, sec, e in bg_stats if e is None and sec is not None]
    med = f", median {statistics.median(ok):.2f} s" if ok else ""
    failed = f", {len(bg_stats) - len(ok)} failed" if len(ok) < len(bg_stats) else ""
    print(f"    Background: {len(bg_stats)} queries ran on {a.bg_port}{med}{failed}")
  if a.csv:
    with open(a.csv, "w") as f:
      f.write("round\top\tlag_s\tpolls\n")
      for r in rows:
        f.write("\t".join(map(str, r)) + "\n")
  sys.exit(1 if any(missed.values()) else 0)


if __name__ == "__main__":
  main()
