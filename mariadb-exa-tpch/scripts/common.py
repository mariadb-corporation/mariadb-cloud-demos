"""Shared by the scripts: the client option file, the scale factor of the data on the service, the results folder
and the comment that load.sh writes on the tables."""
import os, pathlib, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CNF = os.environ.get("EXA_CNF", str(ROOT / "exa.cnf"))
DB = os.environ.get("DB", "tpch")
TABLES = ["region", "nation", "supplier", "customer", "part", "partsupp", "orders", "lineitem"]
RESULTS_ROOT = ROOT / "results"
ORDERS_PER_SF = 1_500_000  # TPC-H: orders holds exactly 1,500,000 rows per unit of scale factor


def sql(port, stmt, timeout=60):
  """Runs one SQL string on port with the client option file; returns (ok, output)."""
  cmd = ["mariadb", f"--defaults-extra-file={CNF}", "-P", str(port), "-N", "-B", "-s", "-e", stmt]
  try:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
  except subprocess.TimeoutExpired:
    return False, "timed out"
  return p.returncode == 0, (p.stdout + p.stderr).strip()


def sf_name(sf):
  return f"{float(sf):g}"


def results_dir(sf):
  """results/sf-<SF>/ (git ignored): one folder per scale factor, so the name cannot be anything else."""
  return RESULTS_ROOT / f"sf-{sf_name(sf)}"


def latest_results_dir():
  """The results/sf-*/ folder whose files changed last, or None. For scripts that only read result files."""
  dirs = [d for d in RESULTS_ROOT.glob("sf-*") if d.is_dir()]
  return max(dirs, key=lambda d: max((f.stat().st_mtime for f in d.iterdir()), default=0), default=None)


def detect_sf():
  """Scale factor of the data in DB on port 3306, from the row count of orders; None when it is not loaded."""
  ok, out = sql(3306, f"SELECT COUNT(*) FROM `{DB}`.orders")
  if not ok or not out.isdigit() or int(out) == 0:
    return None
  return int(out) / ORDERS_PER_SF


def resolve_sf(given=None):
  """The scale factor to work with: the value given, checked against the data on the service, or else detected."""
  detected = detect_sf()
  if given is None:
    if detected is None:
      sys.exit(f"!!! no TPC-H data found in database {DB} on port 3306; load it first (scripts/load.sh) or pass --sf")
    return detected
  try:
    want = float(given)
  except ValueError:
    sys.exit(f"!!! scale factor must be a number, got {given}")
  if detected is not None and abs(detected - want) > 1e-9:
    sys.exit(f"!!! --sf {given} was given, but the data in {DB} on port 3306 is scale factor {sf_name(detected)} "
             f"(orders has {int(detected * ORDERS_PER_SF):,} rows)")
  return want


def marker():
  """The comment on table orders in DB on port 3306 (written by load.sh: scale factor and load time), or None."""
  ok, out = sql(3306, "SELECT TABLE_COMMENT FROM information_schema.TABLES "
                      f"WHERE TABLE_SCHEMA = '{DB}' AND TABLE_NAME = 'orders'")
  return out if ok and out else None


def drop_refusal():
  """Why database DB must not be dropped by this demo, or None when it may be (it holds only TPC-H tables)."""
  ok, out = sql(3306, f"SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = '{DB}'")
  extra = sorted(set(out.split()) - set(TABLES)) if ok else []
  if extra:
    return f"database {DB} also holds tables that are not TPC-H tables ({', '.join(extra)}); drop it yourself if you are sure"
  return None
