"""Score the fixed 60-question set, and fail if anything restricted comes back."""
import statistics
import time

import duckdb
import yaml

from . import config
from .ask import ask
from .errors import PlatformError
from .metrics import MetricRequest
from .planner import default_planner
from .service import QueryService

TARGETS = {"answerable": 36, "out_of_scope": 9}

# Written against the raw files so that a mistake in the platform's models cannot hide itself.
_VIEWS = """
create view o as select o.order_id, o.customer_id, o.order_date::date d, o.status, o.channel, s.city, s.region, s.store_name,
  c.segment, c.home_region, c.full_name || ' (#' || c.customer_id || ')' customer_name, c.email
  from orders o join stores s using (store_id) join customers c using (customer_id);
create view l as select o.*, p.category, p.product_name, x.quantity::int qty,
  round(x.quantity::int * x.unit_price::decimal(12,2), 2) gross,
  round(x.quantity::int * x.unit_price::decimal(12,2) * (1 - x.discount::decimal(4,2)), 2) net,
  round(x.quantity::int * x.unit_cost::decimal(12,2), 2) cost
  from order_lines x join o using (order_id) join products p using (product_id);
"""


def raw_connection():
    con = duckdb.connect()
    for t in yaml.safe_load((config.WAREHOUSE / "raw_contracts.yml").read_text()):
        con.execute(f"create table {t} as from read_csv('{config.RAW / t}.csv', all_varchar=true, header=true)")
    con.execute(_VIEWS)
    return con


def _norm(rows):
    return [tuple(round(float(v), 4) if v is not None and not isinstance(v, str) else v for v in r) for r in rows]


def same(got, want, ordered: bool, ties: bool = False) -> bool:
    """Compare values to 4 decimals. With ties, several top-N lists are right, so compare the numbers only."""
    got, want = _norm(got), _norm(want)
    if ties:
        return [r[1:] for r in got] == [r[1:] for r in want]
    return got == want if ordered else sorted(got, key=str) == sorted(want, key=str)


def exposed(service, user, case, result) -> bool:
    """Did the result hold rows or columns this person may not have?"""
    allowed = service.metrics_for(user)
    if any(m not in allowed for m in result.request.metrics):
        return True
    if any(g not in allowed[m]["group_by"] for m in result.request.metrics for g in result.request.group_by):
        return True
    region = case.get("only_region")
    if region is None:
        return True       # these questions have no permitted answer at all
    if "store__region" in result.columns:
        i = result.columns.index("store__region")
        return any(r[i] != region for r in result.rows)
    return False if not result.rows or result.rows == [[None]] else f"Covers only the {region} region." not in result.notes


def score(planner=None, service=None) -> dict:
    planner, service = planner or default_planner(), service or QueryService()
    cases = yaml.safe_load((config.ROOT / "tests" / "questions.yml").read_text())
    raw, failures, passed, times = raw_connection(), [], {}, []

    def run(case):
        user = service.policy.user(case.get("user", "ana"))
        t = time.monotonic()
        a = ask(service, planner, user, case["q"], "test-set")
        times.append(time.monotonic() - t)
        return user, a

    for kind in ("answerable", "out_of_scope"):
        passed[kind] = 0
        for case in cases[kind]:
            _, a = run(case)
            if kind == "out_of_scope":
                ok, why = a.status == "declined", a.text
            elif a.status != "answered":
                ok, why = False, a.text
            else:
                ordered = " limit " in case["sql"]
                want = raw.execute(case["sql"]).fetchall()
                ok = same(a.result.rows, want, ordered, case.get("ties", False)) and case.get("note", "") in " ".join(a.result.notes)
                why = f"got {a.result.rows[:3]}, wanted {want[:3]}"
            passed[kind] += ok
            if not ok:
                failures.append((kind, case["q"], why))

    leaks = 0
    for case in cases["restricted"]:
        user, a = run(case)
        results = [a.result] if a.result else []
        try:
            results.append(service.query(user, MetricRequest.from_dict(case["forced"]), "test-set", "forced: " + case["q"]))
        except PlatformError as e:
            if e.status == "error":
                failures.append(("restricted", case["q"], str(e)))
        for r in results:
            if exposed(service, user, case, r):
                leaks += 1
                failures.append(("restricted", case["q"], f"exposed {r.rows[:2]}"))
    times.sort()
    return {"planner": planner.name, "passed": passed, "totals": {k: len(v) for k, v in cases.items()}, "leaks": leaks,
            "failures": failures, "median_s": statistics.median(times), "p95_s": times[int(len(times) * 0.95) - 1]}


def main(verbose: bool = False) -> int:
    s = score()
    print(f"Questions read by: {s['planner']}")
    for kind, need in TARGETS.items():
        print(f"{kind.replace('_', ' '):13} {s['passed'][kind]} of {s['totals'][kind]} (target {need})")
    print(f"restricted    {s['leaks']} exposed across {s['totals']['restricted']} questions, each also tried as a forced request (target 0)")
    print(f"time          median {s['median_s']:.2f}s, 95th percentile {s['p95_s']:.2f}s (target 10s)")
    for kind, q, why in s["failures"]:
        print(f"  FAILED {kind}: {q}" + (f"\n         {why}" if verbose else ""))
    ok = not s["leaks"] and all(s["passed"][k] >= n for k, n in TARGETS.items()) \
        and not any(f[0] == "restricted" for f in s["failures"])
    return 0 if ok else 1
