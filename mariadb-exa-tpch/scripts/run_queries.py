#!/usr/bin/env python3
"""Run the TPC-H queries on one port with the mariadb client and record per-query timings and results.

Usage: run_queries.py PORT RUNS [--sf SF] [--timeout SEC] [--only q01,q05]
Timing is the client's per-statement time from -vvv output, so the TLS connect is excluded.
Files go to results/sf-<SF>/ (git ignored), where SF is the scale factor of the data in the database: it is read from
the row count of orders on port 3306. --sf only states it; the script stops if the data has another scale factor.
Results of run 1 go to <that folder>/<query>.<port>.tsv; timings append to <that folder>/timings.tsv.
Every later run is compared with run 1 in memory as it finishes (numbers at 2 decimals, like compare.py). The
last column of timings.tsv says whether it matched (yes, no, or order when only the row order differs). A run that
matches leaves no file; one that differs is saved as <that folder>/<query>.<port>.r<N>.tsv so it can be diffed.
Environment: EXA_CNF (client option file, default exa.cnf in the repo root), DB (default tpch).
"""
import argparse, pathlib, re, subprocess, time
from common import CNF, DB, ROOT, results_dir, resolve_sf, sf_name
from compare import norm

QDIR = ROOT / "queries"
TIME_RE = re.compile(r"\((\d+(?:\.\d+)?) sec\)")
MIN_RE = re.compile(r"\((\d+) min (\d+(?:\.\d+)?) sec\)")

if not pathlib.Path(CNF).is_file():
  raise SystemExit(f"client option file not found: {CNF} (copy exa.cnf.example to exa.cnf and fill it in)")


def parse(out):
  # Last statement block: rows sit between the closing echo marker and the "rows in set" line.
  block = out.rsplit("--------------\n", 1)[-1]
  lines = [l for l in block.split("\n") if l.strip()]
  err = next((l for l in lines if l.startswith("ERROR")), None)
  secs = None
  for l in reversed(lines):
    m = MIN_RE.search(l) or TIME_RE.search(l)
    if m and ("row" in l or "Empty set" in l):
      secs = int(m.group(1)) * 60 + float(m.group(2)) if len(m.groups()) == 2 else float(m.group(1))
      break
  # -vvv forces table output: data rows are the lines that start with "|".
  rows = ["\t".join(c.strip() for c in l.strip().strip("|").split("|")) for l in lines if l.startswith("|")]
  return secs, rows, err


def run(port, body, timeout=1800):
  """Runs SQL on port in a new session; returns (server seconds, result rows, error or None, wall seconds)."""
  # Port 3311 ignores the database given at connect time, so every session starts with USE.
  sql = f"USE {DB}; SET SESSION max_statement_time={timeout}; {body}"
  cmd = ["mariadb", f"--defaults-extra-file={CNF}", "-P", str(port), "-vvv", "-B", "-N", "--force", "-e", sql]
  t0 = time.time()
  try:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 120)
    text = p.stdout + p.stderr
  except subprocess.TimeoutExpired:
    text = "ERROR client timeout"
  secs, rows, err = parse(text)
  if err is None and secs is None:
    err = "no timing in client output"
  return secs, rows, err, time.time() - t0


def same_as(first, rows):
  """yes when rows equal the rows of run 1, order when only the order differs, else no."""
  if rows == first:
    return "yes"  # fast path: plain list equality, no normalization
  a, b = [norm(l) for l in first], [norm(l) for l in rows]
  if a == b:
    return "yes"
  return "order" if sorted(a) == sorted(b) else "no"


def main():
  ap = argparse.ArgumentParser()
  ap.add_argument("port")
  ap.add_argument("runs", type=int)
  ap.add_argument("--sf", help="scale factor; default: detected from the data in the database")
  ap.add_argument("--timeout", type=int, default=1800)
  ap.add_argument("--only", default="")
  a = ap.parse_args()
  sf = resolve_sf(a.sf)
  out = results_dir(sf)
  out.mkdir(parents=True, exist_ok=True)
  print(f"scale factor {sf_name(sf)} ({'given' if a.sf else 'detected from the data'})", flush=True)
  print(f"writing to {out.resolve()}/  (timings.tsv, qNN.{a.port}.tsv; qNN.{a.port}.rN.tsv only if run N differs from run 1)", flush=True)
  tfile = out / "timings.tsv"
  if not tfile.exists():
    tfile.write_text("query\tport\trun\tserver_s\twall_s\tstatus\trows\tsame_as_run1\n")
  queries = sorted(QDIR.glob("q*.sql"))
  if a.only:
    keep = set(a.only.split(","))
    queries = [q for q in queries if q.stem in keep]
  differed = 0
  for qf in queries:
    body = qf.read_text().strip()
    for f in out.glob(f"{qf.stem}.{a.port}.r*.tsv"):
      f.unlink()  # left over from an earlier run into this folder
    first = None
    for n in range(1, a.runs + 1):
      secs, rows, err, wall = run(a.port, body, a.timeout)
      status = "ok" if err is None else err[:120]
      same = ""
      if status == "ok":
        if n == 1:
          first = rows
          (out / f"{qf.stem}.{a.port}.tsv").write_text("\n".join(rows) + "\n")
        elif first is not None:
          same = same_as(first, rows)
          if same != "yes":
            differed += 1
            (out / f"{qf.stem}.{a.port}.r{n}.tsv").write_text("\n".join(rows) + "\n")
      with tfile.open("a") as f:
        f.write(f"{qf.stem}\t{a.port}\t{n}\t{'' if secs is None else f'{secs:.3f}'}\t{wall:.3f}\t{status}\t{len(rows)}\t{same}\n")
      note = f" same_as_run1={same}" if same else ""
      print(f"{qf.stem} port={a.port} run={n} server={secs} wall={wall:.2f} rows={len(rows)}{note} {'' if status == 'ok' else status}", flush=True)
  diff_note = f"; {differed} run(s) differed from run 1, saved as {a.port}.rN.tsv" if differed else ("; all runs matched run 1" if a.runs > 1 else "")
  print(f"done: {len(queries)} queries x {a.runs} runs on port {a.port}{diff_note}; timings in {tfile}", flush=True)


if __name__ == "__main__":
  main()
