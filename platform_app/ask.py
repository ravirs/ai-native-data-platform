"""Answer a plain-English question. The number, definition and notes are written by code, not by the AI model."""
from dataclasses import dataclass

from .errors import Declined, PlatformError
from .planner import Menu, Planner
from .policy import User
from .service import QueryService, Result


@dataclass
class Answer:
    question: str
    status: str                 # answered, declined, denied or error
    text: str
    result: Result | None = None


def menu_for(service: QueryService, user: User) -> Menu:
    mine, info = service.metrics_for(user), service.info
    hidden = [d["label"] for n, d in service._release()[2].definitions.items() if n not in mine]
    return Menu(mine, service.values_for(user), info["data_from"], info["data_through"], hidden)


def ask(service: QueryService, planner: Planner, user: User, question: str, client: str = "web") -> Answer:
    question = question.strip()
    if not question or len(question) > 500:
        return Answer(question, "declined", "Ask a question of up to 500 characters.")
    try:
        plan = planner.plan(question, menu_for(service, user))
        if plan.request is None:
            raise Declined(plan.reason)
    except PlatformError as e:
        service.record_refusal(user, client, question, e.status, str(e))
        return Answer(question, e.status, str(e))
    except Exception as e:
        service.record_refusal(user, client, question, "error", f"{type(e).__name__}: {e}")
        return Answer(question, "error", "The question could not be read. The details are in the audit log.")
    try:
        result = service.query(user, plan.request, client, question)
    except PlatformError as e:
        return Answer(question, e.status, str(e))
    return Answer(question, "answered", headline(service, result), result)


def show(value, unit: str) -> str:
    if value is None:
        return "no data"
    if unit == "percent":
        return f"{value:.1%}"
    if unit == "currency":
        return f"{value:,.2f}"
    return f"{value:,.0f}"


def headline(service: QueryService, r: Result) -> str:
    units = {d["name"]: d["unit"] for d in r.definitions}
    filters = "; ".join(f"{service.label(f.dimension)} {'not ' if f.exclude else ''}{' or '.join(f.values)}"
                        for f in r.request.filters)
    scope = f" ({filters})" if filters else ""
    if not r.rows:
        return f"No matching data{scope}."
    if len(r.rows) == 1:
        row = dict(zip(r.columns, r.rows[0]))
        where = ", ".join(str(row[g]) for g in r.request.group_by if g in row)
        parts = [f"{d['label']}: {show(row[d['name']], units[d['name']])}" for d in r.definitions]
        return (f"{where}. " if where else "") + ", ".join(parts) + scope
    return f"{' and '.join(d['label'] for d in r.definitions)} by " \
           f"{' and '.join(service.label(g).lower() for g in r.request.group_by)}{scope}, {len(r.rows)} rows"
