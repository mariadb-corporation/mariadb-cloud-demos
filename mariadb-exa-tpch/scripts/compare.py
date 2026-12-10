#!/usr/bin/env python3
"""Compare TPC-H result files between two ports after normalizing whitespace and numbers.

Usage: compare.py PORT_A PORT_B [--sf SF]
Reads results/sf-<SF>/ (default: the scale factor folder that changed last). Numbers are compared at 2 decimal places; text is compared with trailing spaces removed.
"""
import argparse, sys
from common import latest_results_dir, results_dir


def norm(line):
  out = []
  for v in line.split("\t"):
    v = v.rstrip()
    try:
      out.append(f"{float(v):.2f}")
    except ValueError:
      out.append(v)
  return tuple(out)


def main():
  ap = argparse.ArgumentParser()
  ap.add_argument("port_a")
  ap.add_argument("port_b")
  ap.add_argument("--sf")
  a = ap.parse_args()
  pa, pb = a.port_a, a.port_b
  outdir = results_dir(a.sf) if a.sf else latest_results_dir()
  if outdir is None or not outdir.is_dir():
    sys.exit("!!! no results found; run scripts/run_queries.py first")
  for fa in sorted(outdir.glob(f"q*.{pa}.tsv")):
    q = fa.name.split(".")[0]
    fb = outdir / f"{q}.{pb}.tsv"
    if not fb.exists():
      print(f"{q}: no {pb} result"); continue
    a = [norm(l) for l in fa.read_text().splitlines() if l.strip()]
    b = [norm(l) for l in fb.read_text().splitlines() if l.strip()]
    if a == b:
      verdict = "same"
    elif sorted(a) == sorted(b):
      verdict = "same rows, different order"
    else:
      diff = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
      verdict = f"DIFFERENT (rows {len(a)} vs {len(b)}, first diff at row {diff + 1})"
    print(f"{q}: {verdict}")


if __name__ == "__main__":
  main()
