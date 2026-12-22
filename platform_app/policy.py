"""Access rules: who may use which columns and rows, applied by rewriting the compiled SQL.

Every table in the query is replaced by a subquery holding only the allowed columns and rows.
Anything not recognized is refused, so a gap in the rules means no access rather than open access.
"""
from dataclasses import dataclass, field

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from . import config
from .errors import Denied, Unverifiable

DB = "warehouse"
# A compiled metric query is made of these. Any other statement or table source is refused.
_FORBIDDEN = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
              exp.Copy, exp.Attach, exp.Detach, exp.Set, exp.Pragma, exp.Star, exp.Parameter, exp.Placeholder)


@dataclass(frozen=True)
class User:
    name: str
    role: str
    attributes: dict = field(default_factory=dict)


@dataclass
class Rewritten:
    sql: str
    rules: list[str]


class Policy:
    def __init__(self, text: str | None = None):
        raw = yaml.safe_load(text or config.POLICY.read_text())
        self.dimensions: dict = raw["dimensions"]
        self.roles: dict = raw["roles"]
        self.users: dict = raw["users"]
        for name, u in self.users.items():
            role = self.roles.get(u.get("role"))
            if role is None:
                raise ValueError(f"User {name} has an unknown role")
            for need in role.get("requires", []):
                if not u.get(need):
                    raise ValueError(f"User {name} needs a value for {need}")
        for rname, role in self.roles.items():
            for table, cond in (role.get("rows") or {}).items():
                if table not in role["columns"]:
                    raise ValueError(f"{rname}: row rule for {table}, which has no column rule")
                sqlglot.parse_one(cond, dialect="duckdb")

    def user(self, name: str) -> User:
        u = self.users.get(name)
        if u is None:
            raise Denied("You are not signed in as a known user.")
        return User(name, u["role"], {k: v for k, v in u.items() if k != "role"})

    def _role(self, user: User) -> dict:
        role = self.roles.get(user.role)
        if role is None:
            raise Denied("Your role has no access rules, so nothing is available to you.")
        return role

    def can(self, user: User, action: str) -> bool:
        return action in self._role(user).get("can", [])

    def note(self, user: User) -> str | None:
        note = self._role(user).get("note")
        return note.format(**user.attributes) if note else None

    def allowed_columns(self, user: User, table: str) -> list[str]:
        return self._role(user)["columns"].get(table, [])

    def allowed_dimensions(self, user: User) -> list[str]:
        return [n for n, d in self.dimensions.items() if d["column"] in self.allowed_columns(user, d["table"])]

    def rewrite(self, sql: str, user: User) -> Rewritten:
        statements = sqlglot.parse(sql, dialect="duckdb")
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            raise Denied("Only a single read query can run.")
        return self.rewrite_tree(statements[0], user)

    def rewrite_tree(self, tree: exp.Expression, user: User) -> Rewritten:
        self._role(user)
        bad = next((n for n in tree.walk() if isinstance(n, _FORBIDDEN) and not
                    (isinstance(n, exp.Star) and isinstance(n.parent, exp.Count))), None)
        if bad is not None:
            raise Denied(f"The query contains {type(bad).__name__.lower()}, which is not allowed.")

        # Check columns first, while names still point at the original tables.
        seen: set[int] = set()
        for scope in traverse_scope(tree):
            # selected_sources is what this SELECT reads; scope.sources would also hold every CTE in view.
            sources = {alias: src for alias, (_, src) in scope.selected_sources.items()}
            tables = {alias: src for alias, src in sources.items() if isinstance(src, exp.Table)}
            for t in tables.values():
                self._known(t, user)
                seen.add(id(t))
            for col in scope.columns:
                if col.table:
                    if col.table not in sources:
                        raise Unverifiable("The query has a column that cannot be traced to its table.")
                    owners = [tables[col.table]] if col.table in tables else []
                elif tables and len(sources) > 1:
                    # With several sources and no prefix, there is no telling which one it reads.
                    raise Unverifiable("The query has a column that cannot be traced to its table.")
                else:
                    owners = list(tables.values())
                for t in owners:
                    if col.name not in self.allowed_columns(user, t.name):
                        raise Denied("This needs data your role may not see.")

        cte_names = {c.alias_or_name for c in tree.find_all(exp.CTE)}
        rules = []
        for t in list(tree.find_all(exp.Table)):
            if not t.db and not t.catalog and t.name in cte_names:
                continue
            if id(t) not in seen:
                raise Unverifiable("The query reads a table that could not be checked.")
            sub, rule = self._guard(t, user)
            t.replace(sub)
            rules.append(rule)
        return Rewritten(tree.sql(dialect="duckdb", pretty=True), sorted(set(rules)))

    def _known(self, t: exp.Table, user: User):
        if not isinstance(t.this, exp.Identifier) or t.catalog != DB or t.db != config.SCHEMA:
            raise Denied("The query reads something other than a published table.")
        if not self.allowed_columns(user, t.name):
            raise Denied("This needs a table your role may not see.")

    def _guard(self, t: exp.Table, user: User) -> tuple[exp.Expression, str]:
        columns = self.allowed_columns(user, t.name)
        inner = exp.select(*[exp.column(c, quoted=True) for c in columns]).from_(self._table(t.name))
        cond = (self._role(user).get("rows") or {}).get(t.name)
        rule = f"{t.name}: every row"
        if cond:
            tree = sqlglot.parse_one(cond, dialect="duckdb")
            for ref in list(tree.find_all(exp.Table)):
                ref.replace(self._table(ref.name))
            for p in list(tree.find_all(exp.Placeholder)):
                value = user.attributes.get(p.name)
                if not value:
                    raise Denied(f"Your account has no {p.name} set, so nothing can be shown.")
                literal = exp.Literal.string(str(value))
                if p is tree:
                    tree = literal
                else:
                    p.replace(literal)
            inner = inner.where(tree)
            rule = f"{t.name}: rows where {tree.sql(dialect='duckdb')}"
        return inner.subquery(t.alias_or_name), rule

    @staticmethod
    def _table(name: str) -> exp.Table:
        return exp.table_(name, db=config.SCHEMA, catalog=DB, quoted=True)
