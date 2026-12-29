"""Leaves out of every query what the current user may not view, also where it joins or counts another table."""

from functools import cache

from django.apps import apps
from django.core.exceptions import EmptyResultSet, FullResultSet
from django.db.models import Q
from django.db.models.sql.datastructures import Join
from django.db.models.sql.where import AND, WhereNode

from angee.base import current_user
from angee.base.models import BaseModel
from angee.iam.access import EVERY, access_of
from angee.iam.cte import FilteredQuery, where


class PermissionJoin(Join):
    """Joins only the records that the current user may view."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        link = getattr(self.join_field, "remote_field", None)
        # The parent of a child model holds the rest of the same record, and the child's own rule decides.
        self.is_parent = getattr(link, "parent_link", False)
        # Any other record may be hidden, also where the link is required. A LEFT JOIN then keeps the row.
        self.nullable = self.nullable or not self.is_parent

    def as_sql(self, compiler, connection):
        sql, params = super().as_sql(compiler, connection)
        if self.is_parent:
            return sql, params
        try:
            condition, condition_params = compiler.compile(viewable(self))
        except FullResultSet:
            return sql, params
        except EmptyResultSet:
            condition, condition_params = "1 = 0", []
        return f"{sql} AND ({condition})", [*params, *condition_params]


class PermissionQuery(FilteredQuery):
    """The query of every queryset that doesn't come from `Model.unfiltered`."""

    join_class = PermissionJoin

    def condition(self):
        """Return the condition of the main table, the first one in use. `PermissionJoin` adds those of the others."""
        if self.combinator:  # The parts of a union are filtered one by one.
            return WhereNode()
        used = (alias for alias in self.alias_map if self.alias_refcount[alias])
        return viewable(self.alias_map[next(used, None) or self.get_initial_alias()])

    def has_filters(self):
        """Django asks this before `tags.clear()` and `tags.remove()`, which would otherwise take hidden tags too."""
        return True

    def chain(self, klass=None):
        query = super().chain(klass)
        if klass:  # `update()` goes on with Django's UpdateQuery, which wouldn't add the condition itself.
            query.where = WhereNode([query.where, PermissionQuery.condition(query)], AND)
        return query


def viewable(table):
    """Return the condition for the rows of a table in a query that the current user may view."""
    user, model = current_user.get_current_user(), protected_models().get(table.table_name)
    if user is None or model is None:
        return WhereNode()
    condition = viewable_links(model, user) if model._meta.auto_created else access_of(user).condition(model, "view")
    return where(model, condition, table.table_alias)


def viewable_links(through, user):
    """Return the condition for the rows of a many-to-many table: both records must be viewable."""
    condition = Q()
    for field in through._meta.fields:
        if field.related_model and issubclass(field.related_model, BaseModel):
            access = access_of(user)
            if access.condition(field.related_model, "view") != EVERY:
                condition &= Q(**{f"{field.name}__in": access.records(field.related_model, "view")})
    return condition


@cache
def protected_models():
    models = apps.get_models(include_auto_created=True)
    return {
        model._meta.db_table: model
        for model in models
        if (issubclass(model, BaseModel) or model._meta.auto_created) and not model._meta.proxy
    }
