"""Searchable list of tables, columns and metrics. Drafted descriptions stay drafts until a steward approves them."""
import json
import os
import sqlite3
from datetime import datetime, timezone

from . import config
from .errors import Declined, Denied
from .policy import User
from .service import QueryService

_SCHEMA = """create table if not exists descriptions (
  id integer primary key, object text not null, text text not null, status text not null default 'draft',
  drafted_by text not null, drafted_at text not null, decided_by text, decided_at text)"""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Catalog:
    def __init__(self, service: QueryService):
        self.service = service
        config.DATA.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.execute(_SCHEMA)

    def _db(self):
        con = sqlite3.connect(config.CATALOG_DB, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def _models(self) -> dict:
        manifest = json.loads((self.service._release()[0] / "manifest.json").read_text())
        names = {k: n["name"] for k, n in {**manifest["nodes"], **manifest["sources"]}.items()}
        return {n["name"]: {"description": n["description"], "columns": n["columns"],
                            "built_from": [names[d] for d in n["depends_on"]["nodes"] if d in names]}
                for n in manifest["nodes"].values() if n["resource_type"] == "model" and n["schema"] == config.SCHEMA}

    def _approved(self) -> dict[str, str]:
        with self._db() as con:
            return {r["object"]: r["text"] for r in con.execute(
                "select object, text from descriptions where status = 'approved' order by id")}

    def entries(self, user: User) -> list[dict]:
        """Only what this person may use. Restricted tables and columns are left out."""
        approved, out = self._approved(), []
        for m in self.service.metrics_for(user).values():
            out.append({"kind": "metric", "name": m["name"], "label": m["label"], "description": m["description"],
                        "owner": m["owner"], "detail": "Break down by: " + ", ".join(
                            self.service.label(g).lower() for g in m["group_by"])})
        for name, t in self._models().items():
            allowed = self.service.policy.allowed_columns(user, name)
            if not allowed:
                continue
            out.append({"kind": "table", "name": name, "label": name, "owner": "",
                        "description": approved.get(name) or t["description"],
                        "detail": "Built from: " + (", ".join(t["built_from"]) or "nothing")})
            for c in allowed:
                key = f"{name}.{c}"
                out.append({"kind": "column", "name": key, "label": key, "owner": "",
                            "description": approved.get(key) or t["columns"].get(c, {}).get("description", ""),
                            "detail": t["columns"].get(c, {}).get("data_type") or ""})
        return out

    def search(self, user: User, text: str = "") -> list[dict]:
        words = text.lower().replace("_", " ").split()

        def score(e):
            name = f"{e['name']} {e['label']}".lower().replace("_", " ")
            rest = f"{e['description']} {e['detail']}".lower().replace("_", " ")
            hits = [3 if w in name else 1 if w in rest else 0 for w in words]
            return sum(hits) if all(hits) else 0
        ranked = [(score(e), e) for e in self.entries(user)]
        return [e for s, e in sorted(ranked, key=lambda p: -p[0]) if s or not words]

    # -- drafts ------------------------------------------------------------------------------------------------
    def _steward(self, user: User):
        if not self.service.policy.can(user, "approve_descriptions"):
            raise Denied("Only a data steward can work on descriptions.")

    def missing(self, user: User) -> list[str]:
        self._steward(user)
        pending = {d["object"] for d in self.drafts(user)}
        return [e["name"] for e in self.entries(user)
                if e["kind"] == "column" and not e["description"] and e["name"] not in pending]

    def draft(self, user: User, writer=None) -> int:
        """Draft a description for every column that has none. Uses names and types only, never data."""
        todo = self.missing(user)
        if not todo:
            return 0
        writer = writer or default_writer()
        details = {e["name"]: e["detail"] for e in self.entries(user)}
        texts = writer({n: details[n] for n in todo})
        with self._db() as con:
            con.executemany("insert into descriptions (object, text, drafted_by, drafted_at) values (?,?,?,?)",
                            [(n, texts[n].strip(), writer.__name__, _now()) for n in todo if texts.get(n, "").strip()])
        return len([n for n in todo if texts.get(n, "").strip()])

    def drafts(self, user: User) -> list[dict]:
        self._steward(user)
        with self._db() as con:
            return [dict(r) for r in con.execute("select * from descriptions where status = 'draft' order by id")]

    def decide(self, user: User, draft_id: int, approve: bool, text: str | None = None):
        self._steward(user)
        with self._db() as con:
            n = con.execute("update descriptions set status = ?, text = coalesce(?, text), decided_by = ?, decided_at = ? "
                            "where id = ? and status = 'draft'",
                            ("approved" if approve else "rejected", text, user.name, _now(), draft_id)).rowcount
        if not n:
            raise Declined("That draft does not exist or was already decided.")


def claude_writer(columns: dict[str, str]) -> dict[str, str]:
    import anthropic
    r = anthropic.Anthropic(timeout=60).beta.messages.create(
        model=os.environ.get("GDP_MODEL", "claude-opus-5-6"), max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
            "type": "object", "additionalProperties": False, "required": ["items"], "properties": {
                "items": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["name", "description"],
                    "properties": {"name": {"type": "string"}, "description": {"type": "string"}}}}}}}},
        messages=[{"role": "user", "content":
                   "Write a one-sentence description for each of these columns in a retail data warehouse. Say only what "
                   "the name and type support. If the meaning is unclear, say so.\n" + json.dumps(columns)}])
    if r.stop_reason != "end_turn":
        raise Declined("The AI model did not return usable drafts. Try again.")
    items = json.loads(next(b.text for b in r.content if b.type == "text"))["items"]
    return {i["name"]: i["description"] for i in items if i["name"] in columns}


def template_writer(columns: dict[str, str]) -> dict[str, str]:
    """No AI model: a plain placeholder from the column name, for a steward to improve."""
    out = {}
    for name, kind in columns.items():
        table, col = name.split(".")
        words = col.replace("_", " ")
        thing = table.split("_", 1)[1].replace("_", " ")
        out[name] = (f"Identifies the {words[:-3]}." if col.endswith("_id")
                     else f"{words.capitalize()} recorded for {thing}.")
    return out


def default_writer():
    return claude_writer if os.environ.get("ANTHROPIC_API_KEY") else template_writer
