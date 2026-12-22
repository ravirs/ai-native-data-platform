"""The query service. People and agents both come through here, so access rules and audit cannot be skipped."""
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal

import duckdb
import json

from . import config
from .audit import AuditLog
from .errors import Declined, Denied, PlatformError
from .metrics import GRAINS, MAX_ROWS, TIME, Filter, MetricRequest, MetricStore, period_end, period_start
from .policy import Policy, User
from .publish import current_release

TIMEOUT_SECONDS = 15


@dataclass
class Result:
    columns: list[str]
    rows: list[list]
    request: MetricRequest
    definitions: list[dict]
    notes: list[str]        # everything a reader must know to not misread the number
    data_through: str
    built_at: str
    audit_id: str = ""
    sql: str = ""


class QueryService:
    def __init__(self, policy: Policy | None = None, audit: AuditLog | None = None):
        self.policy = policy or Policy()
        self.audit = audit or AuditLog()
        self._lock = threading.Lock()
        self._loaded: tuple | None = None

    # -- the published release ---------------------------------------------------------------------------------
    def _release(self):
        """Pick up a newly published release without a restart. One request uses one release throughout."""
        path = current_release()
        if path is None:
            raise PlatformError("No data has been published yet. Run `gdp build`.")
        with self._lock:
            if self._loaded is None or self._loaded[0] != path:
                store = MetricStore(path)
                self._loaded = (path, json.loads((path / "release.json").read_text()), store, {})
            return self._loaded

    @property
    def info(self) -> dict:
        return self._release()[1]

    # -- what someone may use ----------------------------------------------------------------------------------
    def metrics_for(self, user: User) -> dict[str, dict]:
        """Metrics this person may use, each with the breakdowns they may use. Worked out by compiling each
        metric and running it through the access rules, so this list cannot disagree with what will run."""
        _, _, store, cache = self._release()
        if user.role not in cache:
            dims = self.policy.allowed_dimensions(user)
            out = {}
            for name, d in store.definitions.items():
                try:
                    self.policy.rewrite_tree(store.compile(MetricRequest([name], self._needed(d))), user)
                except Denied:
                    continue
                valid = store.dimensions_for(name)
                time_dims = [d["requires_group_by"]] if d["requires_group_by"] else [TIME + g for g in GRAINS]
                out[name] = {**d, "group_by": time_dims + [x for x in dims if x in valid]}
            cache[user.role] = out
        return cache[user.role]

    @staticmethod
    def _needed(definition: dict) -> list[str]:
        return [definition["requires_group_by"]] if definition["requires_group_by"] else []

    def values_for(self, user: User) -> dict[str, list]:
        allowed = set(self.policy.allowed_dimensions(user))
        return {k: v for k, v in self.info["values"].items() if k in allowed}

    # -- running a request -------------------------------------------------------------------------------------
    def query(self, user: User, request: MetricRequest, client: str, question: str | None = None) -> Result:
        started = time.monotonic()
        entry = {"user": user.name, "role": user.role, "client": client, "question": question,
                 "request": asdict(request), "metrics": list(request.metrics)}
        try:
            path, info, store, _ = self._release()
            entry["release"] = info["release"]
            checked, notes = self._check(user, request)
            entry["request"] = asdict(checked)
            # Ask for one row more than allowed, to know whether any were left out.
            tree = store.compile(replace(checked, limit=checked.limit + 1))
            entry["sql"] = tree.sql(dialect="duckdb", pretty=True)
            safe = self.policy.rewrite_tree(tree, user)
            entry.update(sql=safe.sql, rules=safe.rules)
            columns, rows = self._run(path, safe.sql)
        except PlatformError as e:
            self._record(entry, started, e.status, str(e))
            raise
        except Exception as e:
            self._record(entry, started, "error", f"{type(e).__name__}: {e}")
            raise PlatformError("The query failed. The details are in the audit log.") from e

        order = [columns.index(c) for c in [*checked.group_by, *checked.metrics]]
        columns, rows = [columns[i] for i in order], [[row[i] for i in order] for row in rows]
        if len(rows) > checked.limit:
            rows = rows[:checked.limit]
            notes.append(f"Shows the first {checked.limit} rows only." if request.limit is None
                         else f"Limited to {checked.limit} rows, as asked.")
        if note := self.policy.note(user):
            notes.insert(0, note)
        # Recorded before the result is returned: if the record cannot be written, no data leaves.
        entry["row_count"] = len(rows)
        audit_id = self._record(entry, started, "answered", None)
        return Result(columns, rows, checked, [store.definitions[m] for m in checked.metrics], notes,
                      info["data_through"], info["built_at"], audit_id, safe.sql)

    def record_refusal(self, user: User, client: str, question: str, status: str, reason: str) -> str:
        return self._record({"user": user.name, "role": user.role, "client": client, "question": question},
                            time.monotonic(), status, reason)

    def _record(self, entry, started, status, reason) -> str:
        return self.audit.write(**entry, status=status, reason=reason,
                                duration_ms=round((time.monotonic() - started) * 1000))

    def _check(self, user: User, r: MetricRequest) -> tuple[MetricRequest, list[str]]:
        _, info, store, _ = self._release()
        mine, notes = self.metrics_for(user), []
        if not r.metrics:
            raise Declined("Name at least one metric.")
        for m in r.metrics:
            if m not in store.definitions:
                raise Declined(f"There is no metric called {m!r}.")
            if m not in mine:
                raise Denied(f"Your role may not use {store.definitions[m]['label'].lower()}.")
        if len(set(r.metrics)) != len(r.metrics) or len(set(r.group_by)) != len(r.group_by):
            raise Declined("The same metric or breakdown is listed twice.")

        known = set(self.policy.dimensions) | {TIME + g for g in GRAINS}
        allowed = set(self.policy.allowed_dimensions(user)) | {TIME + g for g in GRAINS}
        for d in [*r.group_by, *(f.dimension for f in r.filters)]:
            if d not in known:
                raise Declined(f"There is no breakdown called {d!r}.")
            if d not in allowed:
                raise Denied(f"Your role may not group or filter by {self.policy.dimensions[d]['label'].lower()}.")
        for m in r.metrics:
            for d in r.group_by:
                if d not in mine[m]["group_by"]:
                    raise Declined(f"{mine[m]['label']} cannot be broken down by {self.label(d).lower()}.")
            for f in r.filters:
                if f.dimension not in mine[m]["group_by"] or f.dimension.startswith(TIME):
                    raise Declined(f"{mine[m]['label']} cannot be filtered by {self.label(f.dimension).lower()}.")
            if (need := mine[m]["requires_group_by"]) and need not in r.group_by:
                raise Declined(f"{mine[m]['label']} needs a breakdown by month.")

        filters = [Filter(f.dimension, self._match(f, info), f.exclude) for f in r.filters]
        start, end = self._period(r, info, notes)
        limit = MAX_ROWS if r.limit is None else r.limit
        if not isinstance(limit, int) or not 1 <= limit <= MAX_ROWS:
            raise Declined(f"The limit must be between 1 and {MAX_ROWS}.")
        order = r.order_by
        if order and order.lstrip("-") not in [*r.metrics, *r.group_by]:
            raise Declined("Order by one of the metrics or breakdowns in the request.")
        if not order and r.group_by:
            times = [g for g in r.group_by if g.startswith(TIME)]
            order = times[0] if times else "-" + r.metrics[0]
        return MetricRequest(r.metrics, r.group_by, filters, start, end, order, limit), notes

    def _match(self, f: Filter, info: dict) -> list[str]:
        if not f.values:
            raise Declined("A filter needs at least one value.")
        known = info["values"].get(f.dimension)
        if known is None:        # personal columns: their values are not listed anywhere
            return [str(v) for v in f.values]
        by_lower = {str(k).lower(): k for k in known}
        out = []
        for v in f.values:
            hit = by_lower.get(str(v).strip().lower())
            if hit is None:
                hint = f" Known values: {', '.join(known)}." if len(known) <= 12 else ""
                raise Declined(f"{self.label(f.dimension)} has no value {str(v)!r}.{hint}")
            out.append(hit)
        return out

    @staticmethod
    def _period(r: MetricRequest, info: dict, notes: list[str]) -> tuple[str | None, str | None]:
        if not r.start_date and not r.end_date:
            notes.append(f"Covers all dates, {info['data_from']} to {info['data_through']}.")
            if any(g.startswith(TIME) for g in r.group_by):     # keeps comparisons from adding a period after the data
                return info["data_from"], info["data_through"]
            return None, None
        first, last = date.fromisoformat(info["data_from"]), date.fromisoformat(info["data_through"])
        try:
            start = date.fromisoformat(r.start_date) if r.start_date else first
            end = date.fromisoformat(r.end_date) if r.end_date else last
        except ValueError:
            raise Declined("Write dates as YYYY-MM-DD.") from None
        if start > end:
            raise Declined("The start date is after the end date.")
        if end < first or start > last:
            raise Declined(f"There is no data for that period. Data runs from {first} to {last}.")
        if end > last:
            end = last
            notes.append(f"Data ends on {last}.")
        # MetricFlow widens a range to whole periods. Do it here, in the open, so the answer can say so.
        for grain in GRAINS:
            if TIME + grain in r.group_by:
                wide = period_start(start, grain), period_end(end, grain)
                if wide != (start, end):
                    start, end = wide
                    notes.append(f"The dates were widened to whole {grain}s.")
        notes.append(f"Covers {start} to {end}.")
        if end > last:
            notes.append(f"The last period is incomplete: data ends on {last}.")
        return start.isoformat(), end.isoformat()

    def label(self, name: str) -> str:
        if name.startswith(TIME):
            return name.removeprefix(TIME).capitalize()
        d = self.policy.dimensions.get(name)
        return d["label"] if d else name

    @staticmethod
    def _run(path, sql: str) -> tuple[list[str], list[list]]:
        con = duckdb.connect(str(path / "warehouse.duckdb"), read_only=True,
                             config={"enable_external_access": "false", "lock_configuration": "true"})
        timer = threading.Timer(TIMEOUT_SECONDS, con.interrupt)
        timer.start()
        try:
            cur = con.execute(sql)
            columns = [c[0] for c in cur.description]
            return columns, [[_plain(v) for v in row] for row in cur.fetchall()]
        except duckdb.InterruptException:
            raise PlatformError(f"The query took longer than {TIMEOUT_SECONDS} seconds and was stopped.") from None
        finally:
            timer.cancel()
            con.close()


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    return v
