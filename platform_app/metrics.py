"""Metric definitions, and compiling a metric request to SQL with MetricFlow."""
import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import sqlglot
from metricflow.engine.metricflow_engine import MetricFlowEngine, MetricFlowQueryRequest
from metricflow.protocols.sql_client import SqlEngine
from metricflow.sql.render.duckdb_renderer import DuckDbSqlPlanRenderer
from metricflow_semantics.errors.error_classes import InvalidQueryException
from metricflow_semantics.model.dbt_manifest_parser import parse_manifest_from_dbt_generated_manifest
from metricflow_semantics.model.semantic_manifest_lookup import SemanticManifestLookup
from sqlglot import exp

from .errors import Declined

GRAINS = ("day", "week", "month", "quarter", "year")
TIME = "metric_time__"
MAX_ROWS = 1000


@dataclass
class Filter:
    dimension: str
    values: list[str]
    exclude: bool = False


@dataclass
class MetricRequest:
    metrics: list[str]
    group_by: list[str] = field(default_factory=list)
    filters: list[Filter] = field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    order_by: str | None = None      # a metric or breakdown name; "-" in front means largest first
    limit: int | None = None

    @classmethod
    def from_dict(cls, d: dict) -> "MetricRequest":
        d = {k: v for k, v in d.items() if v is not None}
        d["filters"] = [f if isinstance(f, Filter) else Filter(**f) for f in d.get("filters", [])]
        return cls(**d)


class _CompileOnly:
    """MetricFlow asks for a SQL client. This one can only render SQL; it has no way to run a query."""
    sql_engine_type = SqlEngine.DUCKDB
    sql_plan_renderer = DuckDbSqlPlanRenderer()

    def render_bind_parameter_key(self, key: str) -> str:
        raise NotImplementedError

    def __getattr__(self, name):
        raise NotImplementedError(f"MetricFlow may not {name}: queries run only through the query service")


def period_start(d: date, grain: str) -> date:
    return {"day": d, "week": d - timedelta(days=d.weekday()), "month": d.replace(day=1),
            "quarter": date(d.year, 3 * ((d.month - 1) // 3) + 1, 1), "year": date(d.year, 1, 1)}[grain]


def period_end(d: date, grain: str) -> date:
    s = period_start(d, grain)
    if grain in ("day", "week"):
        return s + timedelta(days=0 if grain == "day" else 6)
    months = {"month": 1, "quarter": 3, "year": 12}[grain]
    m = s.month - 1 + months
    return date(s.year + m // 12, m % 12 + 1, 1) - timedelta(days=1)


class MetricStore:
    def __init__(self, release: Path):
        text = (release / "semantic_manifest.json").read_text()
        manifest = json.loads((release / "manifest.json").read_text())
        self.definitions: dict[str, dict] = {}
        self.internal: set[str] = set()
        for m in manifest["metrics"].values():
            meta = m["config"].get("meta") or m.get("meta") or {}
            if meta.get("building_block"):
                self.internal.add(m["name"])
                continue
            self.definitions[m["name"]] = {
                "name": m["name"], "label": m["label"], "description": m["description"],
                "owner": meta["owner"], "unit": meta["unit"], "requires_group_by": meta.get("requires_group_by")}
        self._engine = MetricFlowEngine(
            SemanticManifestLookup(parse_manifest_from_dbt_generated_manifest(text)), _CompileOnly())
        self._lock = threading.Lock()    # MetricFlow numbers its aliases from shared state

    def dimensions_for(self, metric: str) -> set[str]:
        with self._lock:
            return {d.dunder_name for d in self._engine.simple_dimensions_for_metrics([metric])}

    def compile(self, r: MetricRequest) -> exp.Expression:
        """Return a parsed query. Filter values never pass through MetricFlow's templates or string building:
        a marker goes in, and is swapped for a real literal in the parsed SQL."""
        markers, where = {}, []
        for f in r.filters:
            names = []
            for v in f.values:
                key = f"gdpvalue{len(markers)}x"
                markers[key] = v
                names.append(f"'{key}'")
            op = "not in" if f.exclude else "in"
            where.append(f"{{{{ Dimension('{f.dimension}') }}}} {op} ({', '.join(names)})")
        at = lambda s: datetime.fromisoformat(s) if s else None
        try:
            with self._lock:
                sql = self._engine.explain(MetricFlowQueryRequest.create(
                    metric_names=r.metrics, group_by_names=r.group_by or None, where_constraints=where or None,
                    time_constraint_start=at(r.start_date), time_constraint_end=at(r.end_date),
                    order_by_names=[r.order_by] if r.order_by else None, limit=r.limit)).sql_statement
        except InvalidQueryException as e:
            raise Declined("Those metrics and breakdowns cannot be combined.") from e
        if sql.bind_parameter_set.param_items:
            raise Declined("That request needs a kind of filter this service does not support.")
        tree = sqlglot.parse_one(sql.sql, dialect="duckdb")
        for lit in tree.find_all(exp.Literal):
            if lit.is_string and lit.this in markers:
                lit.replace(exp.Literal.string(markers[lit.this]))
        return tree
