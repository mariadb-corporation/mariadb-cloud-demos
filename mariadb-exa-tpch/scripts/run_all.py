#!/usr/bin/env python3
"""One command for the whole flow: check the service, generate data, load, baseline, compare, demo.

Usage: run_all.py [--sf SF | --quick] [--reload] [--yes]

  --sf SF      TPC-H scale factor (default: env SF, else 1)
  --quick      scale factor 0.05, a smoke test of about 2 minutes
  --reload     if tpch already holds data that does not match the scale factor, drop it on 3306 and load again
               (asks first unless --yes; refuses if the database holds tables other than the TPC-H ones)
  --yes        do not ask before dropping

Steps: 1 preflight, 2 data, 3 load, 4 baseline (every query on 3306 and on 3310), 5 compare results,
6 demo. Results go to results/sf-<SF>/ and are replaced on every run for that scale factor. The freshness test and the router passes are separate
(scripts/freshness.py, scripts/learn.py).
Generated data is kept per scale factor in data/sf-<SF>/ and reused on later runs, so switching scale factors
back and forth does not regenerate anything.
Environment: EXA_CNF (client option file, default exa.cnf in the repo root), DB (default tpch), SF.
"""
import argparse, os, pathlib, shutil, subprocess, sys, time
from common import CNF, DB, ROOT, TABLES, drop_refusal, marker, results_dir, sf_name, sql as mariadb

SCRIPTS = ROOT / "scripts"
DATA = ROOT / "data"
RESULTS = None  # results/sf-<SF>/, set in main
SF = None  # the scale factor as text, set in main
T0 = time.time()
summary = []


def say(s=""):
  print(s, flush=True)


def human(seconds):
  """Whole seconds as 45s, 2m5s or 1h2m5s."""
  s = int(round(seconds))
  h, s = divmod(s, 3600)
  m, s = divmod(s, 60)
  return (f"{h}h" if h else "") + (f"{m}m" if h or m else "") + f"{s}s"


def die(msg, code=1):
  say(f"!!! {msg}")
  sys.exit(code)


def step(n, title):
  say()
  say(f"=== [{n}/6] {title}")


def run_child(cmd, env=None, capture=False):
  e = dict(os.environ, **(env or {}))
  if capture:
    # Show the output as it comes and keep a copy.
    p = subprocess.Popen(cmd, cwd=ROOT, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    for l in p.stdout:
      print(l, end="", flush=True)
      lines.append(l)
    p.wait()
    return p.returncode, "".join(lines)
  return subprocess.run(cmd, cwd=ROOT, env=e).returncode, ""


def sf_dir(sf):
  """Directory that holds the generated tables for scale factor sf (1 and 1.0 are the same)."""
  return DATA / f"sf-{float(sf):g}"


def generated(d):
  return (d / ".complete").exists() and all((d / f"{t}.tbl").exists() for t in TABLES)


def adopt_flat_data(sf):
  """Moves data/*.tbl from an older run (one scale factor, marked by data/.sf) into its sf directory."""
  marker = DATA / ".sf"
  if not marker.exists() or not all((DATA / f"{t}.tbl").exists() for t in TABLES):
    return
  d = sf_dir(marker.read_text().strip())
  if generated(d):
    return
  d.mkdir(parents=True, exist_ok=True)
  for t in TABLES:
    shutil.move(str(DATA / f"{t}.tbl"), str(d / f"{t}.tbl"))
  (d / ".complete").write_text("")
  marker.unlink()


def line_count(path):
  with open(path, "rb") as f:
    return sum(1 for _ in f)


def counts(port):
  """Row counts of all tables on port, or None when the database or a table is missing."""
  ok, out = mariadb(port, f"USE {DB}; " + " ".join(f"SELECT '{t}', COUNT(*) FROM {t};" for t in TABLES))
  if not ok:
    return None
  rows = [l.split("\t") for l in out.splitlines() if "\t" in l]
  return {r[0]: int(r[1]) for r in rows} if len(rows) == len(TABLES) else None


def connect_hint(err):
  """A likely cause and fix for a failed connection, from the client's error text."""
  e = err.lower()
  if "unknown mysql server host" in e or "(2005)" in e or "name or service not known" in e:
    return f"The host in {CNF} does not resolve. Check the spelling, or whether the service still exists in the portal."
  if "access denied" in e or "(1045)" in e:
    return f"The service answered but refused the login. Check user and password in {CNF}."
  if "ssl" in e or "tls" in e:
    return f"TLS negotiation failed. Remove the ssl-verify-server-cert line from {CNF} if it is there, or use a newer mariadb client."
  if "timed out" in e or "(2002)" in e or "(2003)" in e or "(110)" in e or "(115)" in e or "connection refused" in e:
    return ("No answer from the service. Add this machine's public IP to the service's IP allowlist in the portal, "
            f"and check that the host in {CNF} is right and the service is running.")
  return None


def fail_connect(what, out, extra=""):
  hint = connect_hint(out)
  msg = f"cannot connect on {what}: {out}"
  if hint:
    msg += f"\n    {hint}"
  elif extra:
    msg += f"\n    {extra}"
  die(msg)


def preflight(sf, need_build):
  step(1, "Preflight")
  if not pathlib.Path(CNF).is_file():
    die(f"client option file not found: {CNF} (copy exa.cnf.example to exa.cnf and fill it in)")
  text = pathlib.Path(CNF).read_text()
  if "<" in text and ">" in text:
    die(f"{CNF} still has placeholders; fill in host, user and password")
  need = ["mariadb", "python3"] + (["git", "make"] if need_build else [])
  missing = [b for b in need if not shutil.which(b)]
  if need_build and not (shutil.which("cc") or shutil.which("gcc")):
    missing.append("a C compiler (cc or gcc)")
  if missing:
    die("missing on this machine: " + ", ".join(missing))
  say(f"    tools: {', '.join(need)} found")

  ok, out = mariadb(3306, "SELECT VERSION()", timeout=30)
  if not ok:
    fail_connect("port 3306", out, f"Check host, user and password in {CNF} and that this machine's public IP is in the service allowlist.")
  say(f"    3306  MariaDB {out}")
  ok, out = mariadb(3310, "SELECT 1", timeout=30)
  if not ok:
    fail_connect("port 3310 (smart router)", out, "Is Exa enabled on this service?")
  say("    3310  smart router reachable")
  ok, out = mariadb(3311, "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA", timeout=30)
  if not ok:
    fail_connect("port 3311 (Exa direct)", out, "Is Exa enabled on this service?")
  if "MAXSCALE_CDC" not in out.split():
    die("port 3311 answers but does not look like Exa with CDC (no MAXSCALE_CDC schema)")
  say("    3311  Exa reachable, CDC schema present")

  free = shutil.disk_usage(ROOT).free / 1e9
  # about 1.1 GB of .tbl files per scale factor, and load.sh splits one table at a time on top of that
  need_gb = 1.2 * sf + 0.3
  if free < need_gb:
    die(f"about {need_gb:.1f} GB needed for scale factor {sf}, {free:.1f} GB free in {ROOT}")
  say(f"    disk: {free:.0f} GB free, about {need_gb:.1f} GB needed")
  if sf >= 10:
    say("    note: scale factor 10 or more; run from a VM in the same cloud region as the service")


def step_data(sf):
  step(2, f"Data, scale factor {sf}")
  d = sf_dir(sf)
  if generated(d):
    say(f"    <<< reusing {d.relative_to(ROOT)}/ (already generated, nothing to do)")
    return
  t = time.time()
  rc, _ = run_child([str(SCRIPTS / "gen-data.sh")], env={"SF": str(sf), "DATA": str(d), "NESTED": "1"})
  if rc:
    die("gen-data.sh failed")
  (d / ".complete").write_text("")
  took = time.time() - t
  say(f"    <<< generated in {human(took)}")
  summary.append(("data generation", f"{took:.0f} s"))


def confirm(msg, yes):
  if yes:
    return True
  if not sys.stdin.isatty():
    return False
  return input(f"{msg} [y/N] ").strip().lower() in ("y", "yes")


def step_load(sf, reload, yes):
  step(3, "Load")
  d = sf_dir(sf)
  want = {t: line_count(d / f"{t}.tbl") for t in TABLES}
  have = counts(3306)
  if have is not None and have == want:
    say(f"    <<< {DB} on 3306 already has the generated rows; checking Exa")
    wait_exa(want)
    return
  if have is not None and any(have.values()):
    say(f"    {DB} on 3306 holds data that differs from the generated scale factor (lineitem {have['lineitem']:,} rows, expected {want['lineitem']:,})")
    if not reload:
      die(f"run again with --reload to drop database {DB} on 3306 and load again")
    why = drop_refusal()
    if why:
      die(f"not dropping: {why}")
    loaded = marker()
    detail = f" ({loaded})" if loaded else ""
    if not confirm(f"    Drop database {DB} on 3306{detail} and load again?", yes):
      die("not dropping without a yes; run with --yes to skip the question", 2)
    ok, out = mariadb(3306, f"DROP DATABASE {DB}")
    if not ok:
      die(f"drop failed: {out}")
    say(f"    <<< dropped {DB}; Exa follows through CDC within about a second")
  t = time.time()
  rc, _ = run_child([str(SCRIPTS / "load.sh")], env={"DATA": str(d), "NESTED": "1"})
  if rc:
    die("load.sh failed")
  summary.append(("load + CDC into Exa", f"{time.time() - t:.0f} s"))


def wait_exa(want, limit=300):
  t = time.time()
  while time.time() - t < limit:
    got = counts(3311)
    if got == want:
      say("    <<< Exa has every row")
      return
    time.sleep(5)
  die(f"Exa does not have all rows after {limit} s")


def step_baseline():
  step(4, "Baseline: all 22 queries on 3306 (once) and 3310 (twice)")
  if RESULTS.exists():
    shutil.rmtree(RESULTS)
  for port, runs in (("3306", 1), ("3310", 2)):
    t = time.time()
    say(f"    port {port} ...")
    rc = subprocess.run([sys.executable, str(SCRIPTS / "run_queries.py"), port, str(runs), "--sf", SF],
                        cwd=ROOT, capture_output=True, text=True).returncode
    if rc:
      die(f"run_queries.py failed on {port}")
    say(f"    <<< done in {time.time() - t:.0f} s")
  tot = {"3306": 0.0, "3310": 0.0}
  bad = []
  for l in (RESULTS / "timings.tsv").read_text().splitlines()[1:]:
    f = l.split("\t")
    q, port, run, secs, _, status = f[:6]
    if status != "ok":
      bad.append(f"{q} on {port}: {status}")
    elif len(f) > 7 and f[7] == "no":
      bad.append(f"{q} on {port}: run {run} returned different rows than run 1 (see {q}.{port}.r{run}.tsv)")
    elif (port == "3306" and run == "1") or (port == "3310" and run == "2"):
      tot[port] += float(secs)
  if bad:
    die("query errors:\n    " + "\n    ".join(bad))
  say(f"    <<< totals: 3306 {tot['3306']:.1f} s, 3310 {tot['3310']:.1f} s, {tot['3306'] / max(tot['3310'], 0.001):.1f}x")
  summary.append(("22 queries on 3306", f"{tot['3306']:.1f} s"))
  summary.append(("22 queries on 3310 (run 2)", f"{tot['3310']:.1f} s"))
  return tot


def step_compare():
  step(5, "Compare results between 3306 and 3310")
  p = subprocess.run([sys.executable, str(SCRIPTS / "compare.py"), "3306", "3310", "--sf", SF],
                     cwd=ROOT, capture_output=True, text=True)
  lines = [l for l in p.stdout.splitlines() if l.strip()]
  bad = [l for l in lines if not (l.endswith(": same") or l.endswith("different order"))]
  for l in bad:
    say(f"    !!! {l}")
  same = len(lines) - len(bad)
  say(f"    <<< {same} of {len(lines)} results match")
  summary.append(("results matching", f"{same} of {len(lines)}"))
  if bad or p.returncode:
    die("results differ between 3306 and 3310; stopping before the demo")


def step_demo():
  step(6, "Demo")
  rc, _ = run_child([sys.executable, str(SCRIPTS / "demo.py"), "--sf", SF])
  if rc:
    die("demo.py failed")


def main():
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  g = ap.add_mutually_exclusive_group()
  g.add_argument("--sf", help="scale factor (default: env SF, else 1)")
  g.add_argument("--quick", action="store_true", help="scale factor 0.05")
  ap.add_argument("--reload", action="store_true")
  ap.add_argument("--yes", action="store_true")
  a = ap.parse_args()
  global RESULTS, SF
  sf = "0.05" if a.quick else (a.sf or os.environ.get("SF", "1"))
  try:
    float(sf)
  except ValueError:
    die(f"scale factor must be a number, got {sf}")
  SF = sf_name(sf)
  RESULTS = results_dir(sf)

  adopt_flat_data(sf)
  need_build = not generated(sf_dir(sf))
  preflight(float(sf), need_build)
  step_data(sf)
  step_load(sf, a.reload, a.yes)
  step_baseline()
  step_compare()
  step_demo()

  say()
  say(f"=== Summary (scale factor {sf}, database {DB})")
  for k, v in summary:
    say(f"    {k:<32}{v}")
  say(f"    {'total time':<32}{time.time() - T0:.0f} s")


if __name__ == "__main__":
  main()
