#!/usr/bin/env python3
"""Summarize learn.py output next to a 3306 pass from run_queries.py: per-pass 3310 times, MariaDB rows
read (race signal), speedup and result equality.
Usage: analyze.py [--sf SF] [RACE_THRESHOLD_ROWS]   (reads results/sf-<SF>/, default: the folder that changed last)"""
import argparse, csv, sys
from common import latest_results_dir, results_dir
from compare import norm

ap = argparse.ArgumentParser()
ap.add_argument("threshold", nargs="?", type=int, default=10000)
ap.add_argument("--sf")
args = ap.parse_args()
thr = args.threshold
out = results_dir(args.sf) if args.sf else latest_results_dir()
if out is None or not (out / "learn.tsv").exists():
  sys.exit("!!! no learn.tsv found; run scripts/learn.py first")

t3306 = {}
tfile = out / "timings.tsv"
if tfile.exists():
  for r in csv.DictReader(open(tfile), delimiter="\t"):
    if r["port"] == "3306" and r["run"] == "1":
      t3306[r["query"]] = (float(r["server_s"]) if r["server_s"] else None, r["status"])

learn = {}
for r in csv.DictReader(open(out / "learn.tsv"), delimiter="\t"):
  learn.setdefault(r["query"], {})[int(r["pass"])] = r


def f(v, d=2):
  return "-" if v in (None, "", "None") else f"{float(v):.{d}f}"


def rows(path):
  return [norm(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else None


def same(q, p):
  a = rows(out / f"{q}.3306.tsv")
  b = rows(out / f"{q}.3310.p{p}.tsv")
  if a is None or b is None:
    return "-"
  return "same" if a == b else ("same, order differs" if sorted(a) == sorted(b) else "DIFFERENT")


passes = sorted({p for d in learn.values() for p in d})
print("query | 3306 s | " + " | ".join(f"3310 p{p} s (MariaDB rows read)" for p in passes) + " | speedup 3306/3310 last | result")
tot_m = tot_e = 0.0
for q in sorted(learn):
  d = learn[q]
  m, mstat = t3306.get(q, (None, "not run"))
  last = d[max(d)]
  e = float(last["server_s"]) if last["server_s"] not in ("", "None") else None
  sp = f"{m / e:.0f}x" if m and e else "-"
  if m and e:
    tot_m += m; tot_e += e
  cells = []
  for p in passes:
    r = d.get(p)
    if r is None:
      cells.append("-"); continue
    rr = int(r["mariadb_rows_read"])
    cells.append(f"{f(r['server_s'])} ({rr:,}{' race' if rr >= thr else ''})")
  mcell = f(m) if mstat == "ok" else (f"{f(m)} {mstat}" if m else mstat)
  print(f"{q} | {mcell} | " + " | ".join(cells) + f" | {sp} | {same(q, max(d))}")
if tot_e:
  print(f"total (queries with both times) | {tot_m:.1f} | 3310 last pass {tot_e:.1f} | {tot_m / tot_e:.0f}x")
