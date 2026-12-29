"""Writes a subquery that several parts of a query need, such as the folders someone may view, only once.

Without it, the rule of a folder would be repeated for each link to a folder, with the rules of its own parents inside.
With it, the query starts with a common table expression (CTE), `WITH records0_view_folder AS (...)`, and each link
refers to that name.
"""

from collections.abc import Callable, Hashable, Sequence
from contextvars import ContextVar
from functools import partial
from typing import Any

from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import Expression, QuerySet
from django.db.models.sql import Query
from django.db.models.sql.compiler import SQLCompiler

type Sql = tuple[str, Sequence[Any]]

# What the SQL being written has in its WITH so far, as {key: (name, sql, params)}. None between two queries.
_ctes: ContextVar[dict[Hashable, tuple[str, str, Sequence[Any]]] | None] = ContextVar("ctes", default=None)


class CTEQuery(Query):
    """A query that can start with a WITH."""

    def get_compiler(
        self, using: str | None = None, connection: BaseDatabaseWrapper | None = None, elide_empty: bool = True
    ) -> SQLCompiler:
        compiler: SQLCompiler = super().get_compiler(using, connection, elide_empty)
        # Each database has compiler classes of its own, so this replaces the method and not the class.
        # Django passes a connection only for a query inside another one.
        compiler.as_sql = partial(write_sql, compiler, compiler.as_sql, nested=connection is not None)  # type: ignore[method-assign]
        return compiler


class SharedSubquery(Expression):
    """A subquery that a `CTEQuery` writes in its WITH. Two with the same `key` must be the same."""

    def __init__(self, queryset: QuerySet, name: str, key: Hashable) -> None:
        super().__init__(output_field=queryset.model._meta.pk)
        self.query, self.name, self.key = queryset.query, name, key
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


def write_sql(compiler: SQLCompiler, as_sql: Callable[..., Sql], *args: Any, nested: bool, **kwargs: Any) -> Sql:
    """Return the compiler's SQL, with the WITH in front."""
    if _ctes.get() is not None:  # It is itself a part, and the query around it writes the WITH.
        return as_sql(*args, **kwargs)
    ctes: dict[Hashable, tuple[str, str, Sequence[Any]]] = {}
    with _ctes.set(ctes):
        sql, params = as_sql(*args, **kwargs)
    if not ctes:
        return sql, params

    explain = ""
    if info := compiler.query.explain_info:
        explain = compiler.connection.ops.explain_query_prefix(info.format, **info.options) + " "
    parts = ", ".join(f"{name} AS {cte_sql}" for name, cte_sql, _ in ctes.values())
    sql = f"{explain}WITH {parts} {sql.removeprefix(explain)}"
    if nested:  # A part of a union may not start with WITH on SQLite.
        sql = f"SELECT * FROM ({sql}) AS filtered"
    return sql, (*(param for _, _, cte_params in ctes.values() for param in cte_params), *params)
