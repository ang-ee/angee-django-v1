"""Writes a subquery that several parts of a query need, such as the folders someone may view, only once.

Without it, the rule of a folder would be repeated for each link to a folder, with the rules of its own parents inside.
With it, the query starts with a common table expression (CTE), `WITH records0_view_folder AS (...)`, and each link
refers to that name.
"""

from collections.abc import Hashable, Sequence
from contextvars import ContextVar
from functools import cache
from typing import Any

from django.db import connections
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import Expression
from django.db.models.sql import Query
from django.db.models.sql.compiler import SQLCompiler

type Sql = tuple[str, Sequence[Any]]

# What the SQL being written has in its WITH so far, as {key: (name, sql, params)}. None between two queries.
_ctes: ContextVar[dict[Hashable, tuple[str, str, Sequence[Any]]] | None] = ContextVar("ctes", default=None)


class CTECompiler(SQLCompiler):
    """Collect shared subqueries while Django writes SQL, then put them in the WITH."""

    nested = False

    def as_sql(self, *args: Any, **kwargs: Any) -> Sql:
        if _ctes.get() is not None:  # The query around this one writes the WITH.
            return super().as_sql(*args, **kwargs)
        ctes: dict[Hashable, tuple[str, str, Sequence[Any]]] = {}
        with _ctes.set(ctes):
            sql, params = super().as_sql(*args, **kwargs)
        if not ctes:
            return sql, params

        explain = ""
        if info := self.query.explain_info:
            explain = self.connection.ops.explain_query_prefix(info.format, **info.options) + " "
        parts = ", ".join(f"{name} AS {cte_sql}" for name, cte_sql, _ in ctes.values())
        sql = f"{explain}WITH {parts} {sql.removeprefix(explain)}"
        if self.nested:  # A part of a union may not start with WITH on SQLite.
            sql = f"SELECT * FROM ({sql}) AS filtered"
        return sql, (*(param for _, _, cte_params in ctes.values() for param in cte_params), *params)


@cache
def compiler_for_backend(compiler: type[CTECompiler], native: type[SQLCompiler]) -> type[CTECompiler]:
    """Keep the database's own compiler methods in the superclass chain."""
    if issubclass(compiler, native):
        return compiler
    return type(compiler.__name__, (compiler, native), {})


class CTEQuery(Query):
    """A query that can start with a WITH."""

    compiler_class = CTECompiler

    def get_compiler(
        self, using: str | None = None, connection: BaseDatabaseWrapper | None = None, elide_empty: bool = True
    ) -> SQLCompiler:
        if using is None and connection is None:
            raise ValueError("Need either using or connection")
        nested = connection is not None  # Django passes the connection to queries inside another one.
        if using:
            connection = connections[using]
        assert connection is not None
        compiler_class = compiler_for_backend(self.compiler_class, connection.ops.compiler(self.compiler))
        compiler = compiler_class(self, connection, using, elide_empty)
        compiler.nested = nested
        return compiler


class SharedSubquery(Expression):
    """A subquery that a `CTEQuery` writes in its WITH. Two with the same `key` must be the same."""

    def __init__(self, query: Query, name: str, key: Hashable) -> None:
        super().__init__(output_field=query.model._meta.pk)
        self.query, self.name, self.key = query, name, key
        self.query.subquery = True  # In brackets.

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        ctes = _ctes.get()
        if ctes is None:
            return self.query.as_sql(compiler, connection)
        if self.key not in ctes:
            sql, params = self.query.as_sql(compiler, connection)  # This first adds the ones that it needs itself.
            ctes[self.key] = connection.ops.quote_name(f"records{len(ctes)}_{self.name}"), sql, params
        name, _, _ = ctes[self.key]
        return f"(SELECT * FROM {name})", ()
