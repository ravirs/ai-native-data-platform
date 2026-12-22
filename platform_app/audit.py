"""Append-only record of every request, kept apart from the business data."""
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config

FIELDS = ("id", "at", "user", "role", "client", "question", "request", "metrics", "sql", "rules",
          "status", "reason", "row_count", "duration_ms", "release")
_SCHEMA = f"""
create table if not exists audit ({", ".join(FIELDS)});
create trigger if not exists audit_no_update before update on audit
  begin select raise(abort, 'the audit log is append-only'); end;
create trigger if not exists audit_no_delete before delete on audit
  begin select raise(abort, 'the audit log is append-only'); end;
"""


class AuditLog:
    def __init__(self, path: Path | None = None):
        self.path = path or config.AUDIT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = self._connect()
        with con:
            con.executescript(_SCHEMA)
        con.close()

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def write(self, **entry) -> str:
        entry = {"id": uuid.uuid4().hex, "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **entry}
        row = [json.dumps(v) if isinstance(v := entry.get(f), (dict, list)) else v for f in FIELDS]
        con = self._connect()
        try:
            with con:
                con.execute(f"insert into audit values ({','.join('?' * len(FIELDS))})", row)
        finally:
            con.close()
        return entry["id"]

    def read(self, limit: int = 100, user: str | None = None, status: str | None = None,
             text: str | None = None) -> list[dict]:
        where, args = ["1=1"], []
        for col, val in (("user", user), ("status", status)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if text:
            where.append("(question like ? or metrics like ? or sql like ?)")
            args += [f"%{text}%"] * 3
        con = self._connect()
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(
                f"select * from audit where {' and '.join(where)} order by rowid desc limit ?", [*args, limit])]
        finally:
            con.close()
