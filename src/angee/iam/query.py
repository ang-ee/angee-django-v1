"""Leaves out of every query what the current user may not view, also where it joins or counts another table."""

from functools import cache
from typing import Any

from django.apps import apps
from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import BooleanField, Expression, Model, Q
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.datastructures import BaseTable, Join
from django.db.models.sql.where import AND, WhereNode

from angee.base import current_user
from angee.base.models import BaseModel
from angee.iam.access import EVERY, access_of
from angee.iam.cte import CTEQuery, Sql

type Table = BaseTable | Join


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
            condition, condition_params = compiler.compile(viewable(self))  # type: ignore[arg-type]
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
        return compiler.compile(viewable(table))  # type: ignore[arg-type]


class PermissionQuery(CTEQuery):
    """The query of every queryset that doesn't come from `Model.unfiltered`."""

    join_class = PermissionJoin

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.where.add(Viewable(), AND)


def viewable(table: Table) -> WhereNode:
    """Return the condition for the rows of a table in a query that the current user may view."""
    user, model = current_user.get_current_user(), protected_models().get(table.table_name)
    if current_user.in_sudo() or model is None:
        return WhereNode()
    assert user is not None  # Only a `sudo` can be without a user.
    condition = viewable_links(model, user) if model._meta.auto_created else access_of(user).condition(model, "view")
    # `add_q` would do this too, but could take a field for an annotation of the same name.
    node = model._base_manager.filter(condition).query.where
    if not table.table_alias or table.table_alias == table.table_name:
        return node
    return node.relabeled_clone({table.table_name: table.table_alias})


def viewable_links(through: type[Model], user: current_user.User) -> Q:
    """Return the condition for the rows of a many-to-many table: both records must be viewable."""
    condition = Q()
    for field in through._meta.fields:
        if field.related_model and issubclass(field.related_model, BaseModel):
            access = access_of(user)
            if access.condition(field.related_model, "view") != EVERY:
                condition &= Q(**{f"{field.name}__in": access.subquery(field.related_model, "view")})
    return condition


@cache
def protected_models() -> dict[str, type[Model]]:
    models = apps.get_models(include_auto_created=True)
    return {
        model._meta.db_table: model
        for model in models
        if (issubclass(model, BaseModel) or model._meta.auto_created) and not model._meta.proxy
    }
