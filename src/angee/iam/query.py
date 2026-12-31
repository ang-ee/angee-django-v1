"""Leaves out of every query what the current user may not view, also where it joins or counts another table.

A field that they may not view is empty, also when the query filters or sorts by it.
"""

from collections.abc import Callable, Collection
from contextvars import ContextVar
from functools import cache, partial
from typing import Any

from django.apps import apps
from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import BooleanField, Expression, Field, Model, Q
from django.db.models.expressions import Col
from django.db.models.options import Options
from django.db.models.sql import Query
from django.db.models.sql.compiler import SQLCompiler
from django.db.models.sql.datastructures import BaseTable, Join
from django.db.models.sql.where import AND, WhereNode

from angee.base import current_user
from angee.base.models.base import BaseModelMetaclass
from angee.iam.access import EVERY, access_of, either
from angee.iam.cte import CTECompiler, CTEQuery, Sql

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
        if self.is_parent:
            return super().as_sql(compiler, connection)
        # Django can't quote the text in the mask of a joined column. So this joins on the stored columns, and asks
        # whether the user may view them in the ON clause, next to the rule.
        stored = Join(
            self.table_name, self.parent_alias, self.table_alias, self.join_type, self.join_field, self.nullable
        )
        with _in_rule.set(True):
            sql, params = stored.as_sql(compiler, connection)
        conditions = [viewable(self)]
        for fields in self.join_fields:
            for alias, field in zip((self.parent_alias, self.table_alias), fields, strict=True):
                conditions.append(may_view(field.name, record_of(field.get_col(alias), compiler.query)))
        added = [compile_or_constant(partial(compile_rule, compiler), WhereNode(conditions, AND))]
        if self.filtered_relation:
            added.append(compile_or_constant(compiler.compile, self.filtered_relation))
        for condition, condition_params in added:
            if condition:
                sql, params = f"{sql} AND ({condition})", [*params, *condition_params]
        return sql, params


class Viewable(Expression):
    """The condition for the main table of a query. Like a join, it looks up the current user when it is written."""

    output_field = BooleanField()

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        query = compiler.query
        used = (alias for alias in query.alias_map if query.alias_refcount[alias])
        table = query.alias_map[next(used, None) or query.get_initial_alias()]
        return compile_rule(compiler, viewable(table))


class PermissionCompiler(CTECompiler):
    """Compile the query with hidden fields masked wherever they appear."""

    def compile(self, node: Any) -> Sql:
        result = super().compile(node)
        if not isinstance(node, Col) or isinstance(node, PermissionColumn) or node.alias not in self.query.alias_map:
            return result
        return mask_column(self, node.target.name, record_of(node, self.query), result)

    def get_default_columns(
        self,
        select_mask: dict[Any, Any],
        start_alias: str | None = None,
        opts: Options | None = None,
        from_parent: type[Model] | None = None,
    ) -> list[Col]:
        # Django normally skips inherited columns when selecting a reverse child from its parent.
        if from_parent and opts and masks_inherited_columns(from_parent, opts.model):
            from_parent = None
        return super().get_default_columns(select_mask, start_alias, opts, from_parent)

    @classmethod
    def get_select_from_parent(cls, klass_info: dict[str, Any]) -> None:
        for child in klass_info["related_klass_infos"]:
            if child["from_parent"] and masks_inherited_columns(klass_info["model"], child["model"]):
                child["from_parent"] = False  # The child selected its own inherited columns.
        super().get_select_from_parent(klass_info)


class PermissionQuery(CTEQuery):
    """The query of every queryset that doesn't come from `Model.unscoped`."""

    compiler_class = PermissionCompiler
    join_class = PermissionJoin

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.where.add(Viewable(), AND)

    def resolve_ref(
        self, name: str, allow_joins: bool = True, reuse: set[str] | None = None, summarize: bool = False
    ) -> Any:
        expression = super().resolve_ref(name, allow_joins, reuse, summarize)
        # A subquery can compile these references without our join aliases or our compiler.
        columns = {
            col: PermissionColumn(col, record_of(col, self))
            for col in self._gen_cols([expression])
            if not isinstance(col, PermissionColumn) and col.alias in self.alias_map
        }
        return expression.replace_expressions(columns)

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

    def is_nullable(self, field: Field) -> bool:
        """Say that any field can be empty, because it may be hidden. `exclude()` then keeps those records."""
        return not field.primary_key or super().is_nullable(field)


class PermissionColumn(Col):
    """A reference resolved in a permission query, even if compiled in another query."""

    def __init__(self, column: Col, record: tuple[type[Model], str | None]) -> None:
        super().__init__(column.alias, column.target, column.output_field)
        self.column = column
        self.record = record
        self.identity = column.identity  # Django matches references to the same selected column.
        self.possibly_multivalued = column.possibly_multivalued

    def relabeled_clone(self, relabels: dict[str, str]) -> PermissionColumn:
        if self.alias is None:
            return self
        model, alias = self.record
        col = PermissionColumn(self.column.relabeled_clone(relabels), (model, relabels.get(alias, alias)))
        col.possibly_multivalued = self.possibly_multivalued
        return col

    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> Sql:
        result = super().as_sql(compiler, connection)
        return mask_column(compiler, self.target.name, self.record, result)


def record_of(column: Col, query: Query) -> tuple[type[Model], str | None]:
    """Find the record whose rule covers the column, following inheritance joins back to the child."""
    model, alias = column.target.model, column.alias
    while isinstance(join := query.alias_map.get(alias), PermissionJoin) and join.is_parent:
        model, alias = join.join_field.model, join.parent_alias
    return model, alias


def may_view(name: str, record: tuple[type[Model], str | None]) -> WhereNode:
    """Return the condition for viewing a field of a record. It is empty if the user sees the field in every one."""
    if current_user.in_sudo() or _in_rule.get():
        return WhereNode()
    user = current_user.get_current_user()
    assert user is not None
    model, alias = record
    hidden = access_of(user).hidden_fields(model)
    return where(model, hidden[name], alias) if name in hidden else WhereNode()


def mask_column(compiler: SQLCompiler, name: str, record: tuple[type[Model], str | None], value: Sql) -> Sql:
    """Replace a column's value with null where its record's rule hides that field."""
    if not (visible := may_view(name, record)):
        return value
    condition, condition_params = compile_or_constant(partial(compile_rule, compiler), visible)
    sql, params = value
    return f"CASE WHEN {condition or '1 = 1'} THEN {sql} END", (*condition_params, *params)


def masks_inherited_columns(parent: type[Model], child: type[Model]) -> bool:
    """Say whether each model must select and mask its own copy of the inherited columns."""
    if parent is child or not issubclass(child, parent) or current_user.in_sudo():
        return False
    user = current_user.get_current_user()
    assert user is not None
    access = access_of(user)
    hidden_fields = access.hidden_fields(parent).keys() | access.hidden_fields(child).keys()
    # Even equal conditions can match different rows when the child has its own primary key.
    return any(field.name in hidden_fields for field in parent._meta.concrete_fields)


def compile_rule(compiler: SQLCompiler, condition: WhereNode) -> Sql:
    """Write a condition from the rules, which count also for what the user may not view."""
    with _in_rule.set(True):
        return compiler.compile(condition)


def compile_or_constant(write: Callable[[Any], Sql], condition: Any) -> Sql:
    """Write a condition. It is empty if it always holds, and `1 = 0` if it never does."""
    try:
        return write(condition)
    except FullResultSet:
        return "", ()
    except EmptyResultSet:
        return "1 = 0", ()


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
    """Return the condition for the rows of a many-to-many table: both records must be viewable.

    A record of a child model may be viewable as that, although it isn't as its parent.
    """
    condition, access = Q(), access_of(user)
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
