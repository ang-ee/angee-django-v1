"""Leaves out of every query what the current user may not view, also where it joins or counts another table."""

from collections.abc import Collection
from functools import cache
from typing import Any

from django.apps import apps
from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import BooleanField, Expression, Model, Q
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.datastructures import BaseTable, Join
from django.db.models.sql.where import AND, WhereNode

from angee.base.models.base import BaseModelMetaclass
from angee.iam.access import EVERY, UserAccess, current_access, either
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
            condition, condition_params = compiler.compile(viewable(self))
        except FullResultSet:
            return sql, params
        except EmptyResultSet:
            condition, condition_params = "1 = 0", ()
        return f"{sql} AND ({condition})", [*params, *condition_params]


class ViewPermissionFilter(Expression):
    """The condition for the main table of a query. Like a join, it looks up the current user when it is written."""

    output_field = BooleanField()

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        query = compiler.query
        used = (alias for alias in query.alias_map if query.alias_refcount[alias])
        table = query.alias_map[next(used, None) or query.get_initial_alias()]
        return compiler.compile(viewable(table))


class PermissionQuery(CTEQuery):
    """The query of every queryset that doesn't come from `Model.unscoped`."""

    join_class = PermissionJoin

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.where.add(ViewPermissionFilter(), AND)

    def build_filter(self, *args: Any, **kwargs: Any) -> tuple[WhereNode, Collection[str]]:
        """Return the condition and the joins that it needs.

        Django also names the join of `created_by=ann`, which reads only the foreign key, and may then make it an INNER
        JOIN. That would drop the notes whose author the user can't see. So this names only the joins that are read.
        """
        condition, joins = super().build_filter(*args, **kwargs)
        read = set()
        for alias in self._gen_col_aliases([condition]):
            while alias in self.alias_map:
                read.add(alias)
                alias = self.alias_map[alias].parent_alias
        return condition, read.intersection(joins)


def viewable(table: Table) -> WhereNode:
    """Return the condition for the rows of a table in a query that the current user may view."""
    model, access = protected_models().get(table.table_name), current_access()
    if model is None or access.is_admin:
        return WhereNode()
    condition = viewable_links(model, access) if model._meta.auto_created else access.condition(model, "view")
    return where(model, condition, table.table_alias)


def where(model: type[Model], condition: Q, alias: str | None) -> WhereNode:
    """Return a condition on the rows of a table, for a query that has it under an alias."""
    # `add_q` would do this too, but could take a field for an annotation of the same name.
    node = model._base_manager.filter(condition).query.where
    table = model._meta.db_table
    return node if alias in (None, table) else node.relabeled_clone({table: alias})


def viewable_links(through: type[Model], access: UserAccess) -> Q:
    """Return the condition for the rows of a many-to-many table: both records must be viewable.

    A record of a child model may be viewable as that, although it isn't as its parent.
    """
    condition = Q()
    for field in through._meta.fields:
        linked = [
            Q(**{f"{field.name}__in": access.subquery(model, "view")}) if rule != EVERY else EVERY
            for model in protected_models().values()
            if field.related_model and shares_ids(model, field.related_model)
            for rule in [access.condition(model, "view")]
        ]
        if linked:
            condition &= either(linked)
    return condition


def shares_ids(model: type[Model], parent: type[Model]) -> bool:
    """Say whether a record of `model` is one of `parent` with the same id."""
    if model._meta.concrete_model is parent._meta.concrete_model:
        return True
    return issubclass(model, parent) and model._meta.get_ancestor_link(parent) is model._meta.pk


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
