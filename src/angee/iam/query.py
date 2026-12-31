"""Leaves out of every query what the current user may not view, also where it joins or counts another table.

A field that they may not view is empty, also when the query filters or sorts by it.
"""

from collections.abc import Callable
from contextvars import ContextVar
from functools import cache, partial
from typing import Any

from django.apps import apps
from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import BooleanField, Expression, Model, Q
from django.db.models.expressions import Col
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.datastructures import BaseTable, Join
from django.db.models.sql.where import AND, WhereNode

from angee.base import current_user
from angee.base.models.base import BaseModelMetaclass
from angee.iam.access import EVERY, access_of
from angee.iam.cte import CTEQuery, Sql

type Table = BaseTable | Join

_in_rule = ContextVar("in_rule", default=False)


class PermissionJoin(Join):
    """Joins only the records that the current user may view."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        link = getattr(self.join_field, "remote_field", None)
        # The parent of a child model holds the rest of the same record, and the child's own rule decides.
        self.is_parent = getattr(link, "parent_link", False)
        # Any other record may be hidden, also where the link is required. A LEFT JOIN then keeps the row.
        self.nullable = self.nullable or not self.is_parent

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        sql, params = super().as_sql(compiler, connection)
        if self.is_parent:
            return sql, params
        try:
            condition, condition_params = compile_rule(compiler, viewable(self))
        except FullResultSet:
            return sql, params
        except EmptyResultSet:
            condition, condition_params = "1 = 0", []
        return f"{sql} AND ({condition})", [*params, *condition_params]


class Viewable(Expression):
    """The condition for the main table of a query. Like a join, it looks up the current user when it is written."""

    output_field = BooleanField()

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        query = compiler.query
        used = (alias for alias in query.alias_map if query.alias_refcount[alias])
        table = query.alias_map[next(used, None) or query.get_initial_alias()]
        return compile_rule(compiler, viewable(table))


class PermissionQuery(CTEQuery):
    """The query of every queryset that doesn't come from `Model.unscoped`."""

    join_class = PermissionJoin

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.where.add(Viewable(), AND)

    def get_compiler(self, *args: Any, **kwargs: Any) -> SQLCompiler:
        compiler = super().get_compiler(*args, **kwargs)
        compiler.compile = partial(compile_visible, compiler, compiler.compile)  # type: ignore[method-assign]
        return compiler


def compile_visible(compiler: SQLCompiler, compile: Callable[[Any], Sql], node: Any) -> Sql:
    """Write a part of the query. A field is empty in the records where the user may not view it."""
    sql, params = compile(node)
    if not isinstance(node, Col) or current_user.in_sudo() or _in_rule.get():
        return sql, params
    user, model = current_user.get_current_user(), node.target.model
    assert user is not None
    hidden = access_of(user).hidden_fields(model)
    if node.target.name not in hidden:
        return sql, params
    try:
        condition, condition_params = compile_rule(compiler, where(model, hidden[node.target.name], node.alias))
    except EmptyResultSet:
        condition, condition_params = "1 = 0", ()
    return f"CASE WHEN {condition} THEN {sql} END", (*condition_params, *params)


def compile_rule(compiler: SQLCompiler, condition: WhereNode) -> Sql:
    """Write a condition from the rules, which count also for what the user may not view."""
    with _in_rule.set(True):
        return compiler.compile(condition)


def viewable(table: Table) -> WhereNode:
    """Return the condition for the rows of a table in a query that the current user may view."""
    user, model = current_user.get_current_user(), protected_models().get(table.table_name)
    if current_user.in_sudo() or model is None:
        return WhereNode()
    assert user is not None  # Only a `sudo` can be without a user.
    condition = viewable_links(model, user) if model._meta.auto_created else access_of(user).condition(model, "view")
    return where(model, condition, table.table_alias)


def where(model: type[Model], condition: Q, alias: str | None) -> WhereNode:
    """Return a condition on the rows of a table, for a query that has it under an alias."""
    # `add_q` would do this too, but could take a field for an annotation of the same name.
    node = model._base_manager.filter(condition).query.where
    table = model._meta.db_table
    return node if alias in (None, table) else node.relabeled_clone({table: alias})


def viewable_links(through: type[Model], user: current_user.User) -> Q:
    """Return the condition for the rows of a many-to-many table: both records must be viewable."""
    condition = Q()
    for field in through._meta.fields:
        if field.related_model and field.related_model._meta.db_table in protected_models():
            access = access_of(user)
            if access.condition(field.related_model, "view") != EVERY:
                condition &= Q(**{f"{field.name}__in": access.subquery(field.related_model, "view")})
    return condition


@cache
def protected_models() -> dict[str, type[Model]]:
    """Return the models whose queries are filtered, by table. For the table of `auth.Group`, that is `iam.Group`."""
    models = [
        model
        for model in apps.get_models(include_auto_created=True)
        if isinstance(model, BaseModelMetaclass) or model._meta.auto_created
    ]
    models.sort(key=lambda model: not model._meta.proxy)  # A proxy counts only if its original isn't here.
    return {model._meta.db_table: model for model in models}
