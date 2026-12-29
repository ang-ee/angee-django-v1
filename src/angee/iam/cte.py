"""Writes the records that several parts of a query need, such as the folders someone may view, only once.

Without it, the rule of a folder would be repeated for each link to a folder, with the rules of its own parents inside.
With it, the query starts with a common table expression (CTE), `WITH records0_view_folder AS (...)`, and each link
refers to that name.
"""

from contextvars import ContextVar
from functools import partial

from django.db.models.sql import Query
from django.db.models.sql.where import AND, WhereNode

# What the SQL being written has in its WITH so far, as {key: (name, sql, params)}. None between two queries.
_ctes = ContextVar("ctes", default=None)


class FilteredQuery(Query):
    """A query that adds its `condition()` when it is written as SQL, and can start with a WITH."""

    def condition(self):
        raise NotImplementedError

    def get_compiler(self, using=None, connection=None, elide_empty=True):
        # A copy gets the condition, because the same queryset may run again for someone else.
        query = self.clone()
        query.selected = self.selected and self.selected.copy()  # Django adds to it, but doesn't copy it in `clone`.
        query.where = WhereNode([query.where, query.condition()], AND)
        compiler = super(FilteredQuery, query).get_compiler(using, connection, elide_empty)
        # Each database has compiler classes of its own, so this replaces the method and not the class.
        # Django passes a connection only for a query inside another one.
        compiler.as_sql = partial(write_sql, compiler, compiler.as_sql, nested=connection is not None)
        return compiler


class RecordsQuery(FilteredQuery):
    """The records of a model on which someone has a permission. Inside another query, it is written there once."""

    def __init__(self, model, access, permission):
        super().__init__(model)
        self.access, self.permission = access, permission

    def condition(self):
        return where(self.model, self.access.condition(self.model, self.permission), self.get_initial_alias())

    def as_sql(self, compiler, connection):
        """Write the query as a part of another one."""
        ctes = _ctes.get()
        if ctes is None:
            return super().as_sql(compiler, connection)
        (column,) = self.select
        key = self.access, self.model, self.permission, column.target
        if key not in ctes:
            sql, params = super().as_sql(compiler, connection)  # This first adds the ones that it needs itself.
            name = f"records{len(ctes)}_{self.permission}_{self.model._meta.model_name}"
            ctes[key] = connection.ops.quote_name(name), sql, params
        name, _, _ = ctes[key]
        return f"(SELECT * FROM {name})", ()


def where(model, condition, alias):
    """Turn a condition into a part of a query in which the model's table has this alias.

    `add_q` would do that too, but could take a field for an annotation of the same name.
    """
    node = model._base_manager.filter(condition).query.where
    table = model._meta.db_table
    return node if alias == table else node.relabeled_clone({table: alias})


def write_sql(compiler, as_sql, *args, nested, **kwargs):
    """Return the compiler's SQL, with the WITH in front."""
    if _ctes.get() is not None:  # It is itself a part, and the query around it writes the WITH.
        return as_sql(*args, **kwargs)
    ctes = {}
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
