"""Build a new release of the warehouse, and publish it only if every check passes."""
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

from . import config
from .errors import BuildFailed

KEEP_RELEASES = 3


def _fingerprint(raw: Path, contracts: dict) -> str:
    """Same files and same models give the same id, which is how a second run knows there is nothing to do."""
    h = hashlib.sha256()
    files = [raw / f"{t}.csv" for t in sorted(contracts)]
    files += sorted(p for p in config.WAREHOUSE.rglob("*") if p.suffix in (".sql", ".yml")
                    and not {"target", "logs"} & set(p.relative_to(config.WAREHOUSE).parts))
    files.append(config.POLICY)
    for p in files:
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def _check_contract(raw: Path, contracts: dict):
    problems = []
    for table, expected in contracts.items():
        path = raw / f"{table}.csv"
        if not path.exists():
            problems.append(f"{table}.csv is missing")
            continue
        with path.open(newline="") as f:
            found = next(csv.reader(f), [])
        missing, extra = [c for c in expected if c not in found], [c for c in found if c not in expected]
        if missing or extra or len(found) != len(set(found)):
            problems.append(f"{table}.csv: missing {missing or 'nothing'}, unexpected {extra or 'nothing'}")
    if problems:
        raise BuildFailed("Raw files do not match their contract. " + "; ".join(problems))


def current_release() -> Path | None:
    try:
        return config.RELEASES / config.CURRENT.read_text().strip()
    except FileNotFoundError:
        return None


def build(raw: Path | None = None) -> tuple[str, bool]:
    """Return (release id, whether anything changed). Raises BuildFailed and leaves the current release alone."""
    raw = raw or config.RAW
    contracts = yaml.safe_load((config.WAREHOUSE / "raw_contracts.yml").read_text())
    _check_contract(raw, contracts)
    release_id = _fingerprint(raw, contracts)
    now = current_release()
    if now and now.name == release_id:
        return release_id, False

    config.RELEASES.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".build-", dir=config.RELEASES))
    try:
        # The file name becomes the database name inside DuckDB, so it stays the same for every release.
        db = work / "warehouse.duckdb"
        con = duckdb.connect(str(db))
        con.execute("create schema raw")
        for table in contracts:
            con.execute(f"create table raw.{table} as from read_csv(?, all_varchar=true, header=true)",
                        [str(raw / f"{table}.csv")])
        con.close()

        env = {**os.environ, "GDP_DB": str(db), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
               "DBT_USE_COLORS": "false"}
        run = subprocess.run(
            [str(Path(sys.executable).with_name("dbt")), "build", "--project-dir", str(config.WAREHOUSE),
             "--profiles-dir", str(config.WAREHOUSE), "--target-path", str(work / "target"),
             "--log-path", str(work / "logs"), "--no-partial-parse"],
            env=env, capture_output=True, text=True)
        if run.returncode:
            raise BuildFailed("dbt checks failed. " + _failures(work / "target" / "run_results.json", run))

        for name in ("manifest.json", "semantic_manifest.json"):
            shutil.move(work / "target" / name, work / name)
        shutil.rmtree(work / "target")
        shutil.rmtree(work / "logs", ignore_errors=True)
        (work / "release.json").write_text(json.dumps(_describe(db, release_id), indent=1))

        final = config.RELEASES / release_id
        if final.exists():   # built before, then replaced by another release
            shutil.rmtree(work)
        else:
            work.rename(final)
        tmp = config.CURRENT.with_suffix(".tmp")
        tmp.write_text(release_id)
        os.replace(tmp, config.CURRENT)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    _prune(release_id)
    return release_id, True


def _failures(results: Path, run) -> str:
    try:
        bad = [f"{r['unique_id'].split('.')[2]}: {(r['message'] or '').strip()}"
               for r in json.loads(results.read_text())["results"] if r["status"] in ("fail", "error")]
    except (OSError, ValueError, KeyError):
        bad = []
    return "\n".join(bad) or (run.stdout[-2000:] + run.stderr[-2000:])


def _describe(db: Path, release_id: str) -> dict:
    policy = yaml.safe_load(config.POLICY.read_text())
    con = duckdb.connect(str(db), read_only=True)
    try:
        s = config.SCHEMA
        values = {name: [r[0] for r in con.execute(
                      f'select distinct "{d["column"]}" from {s}."{d["table"]}" where "{d["column"]}" is not null order by 1').fetchall()]
                  for name, d in policy["dimensions"].items() if not d.get("personal")}
        first, last = con.execute(f"select min(order_date), max(order_date) from {s}.fct_orders").fetchone()
    finally:
        con.close()
    return {"release": release_id, "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "data_from": first.isoformat(), "data_through": last.isoformat(), "values": values}


def _prune(current: str):
    old = sorted((p for p in config.RELEASES.iterdir() if p.is_dir() and not p.name.startswith(".")
                  and p.name != current), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP_RELEASES - 1:]:
        shutil.rmtree(p, ignore_errors=True)
