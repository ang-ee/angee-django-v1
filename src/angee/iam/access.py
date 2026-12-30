"""Works out what one user may do, from the rules and from what they hold. `User.read_access` reads both."""

import ast
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from functools import reduce
from operator import or_
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models import Model, Q, QuerySet
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from angee.base import current_user
from angee.base.signals import rows_written
from angee.iam import zed
from angee.iam.cte import CTEQuery, SharedSubquery

EVERY = Q()  # No filter.
NONE = Q(pk__in=[])  # Django then doesn't ask the database at all.
NO_RULE = zed.Definition(relations={}, permissions={})


def access_of(user: current_user.User) -> Access:
    """Return what the user may do, read once per block of `user_context`: a request, or an operation on a WebSocket."""
    if not user.is_active:  # An anonymous visitor isn't either.
        return NOBODY
    cache = current_user.cache().setdefault("access", {})
    access: Access | None
    access, hooks = cache.get(user.pk, (None, None))
    # A rollback may undo a change to access. Django then replaces its list of `on_commit` hooks, which tells us.
    if access is None or hooks is not None and hooks is not connection.run_on_commit:
        access = user.read_access()  # type: ignore[attr-defined]  # `iam.User` has it.
        cache[user.pk] = access, connection.run_on_commit if changed_in_this_transaction() else None
    return access


@receiver([post_save, post_delete, m2m_changed, rows_written])
def forget_access(sender: type[Model], **kwargs: Any) -> None:
    """Read the access again after a change to users, groups, roles, rules or grants."""
    models = sender._meta.concrete_model or sender, *sender._meta.all_parents  # The sender may be a proxy or a child.
    if any(model._meta.app_label in ("auth", "iam") for model in models):
        current_user.forget("access")
        connection.access_changed_in = connection.atomic_blocks[:1]  # type: ignore[attr-defined]


def changed_in_this_transaction() -> bool:
    """Say whether access changed since the outermost `atomic` began, which stands for the transaction."""
    return connection.in_atomic_block and connection.atomic_blocks[:1] == getattr(connection, "access_changed_in", None)


@dataclass(eq=False)
class Access:
    """What one user holds, and what that allows. It reads nothing itself: `User.read_access` does."""

    policy: dict[type[Model], zed.Definition] = field(default_factory=dict)  # The rules, as {model: definition}.
    users: list[int] = field(default_factory=list)  # The id of the user, in a list because `NOBODY` has none.
    groups: dict[str, int] = field(default_factory=dict)  # As {name: pk}, like the roles.
    roles: dict[str, int] = field(default_factory=dict)
    permissions: set[str] = field(default_factory=set)  # Such as "notes.view_note", for every record of a model.
    # Record ids, as {(content type, relation): ids}.
    granted: dict[tuple[int, str], Collection[int] | QuerySet] = field(default_factory=dict)
    conditions: dict[tuple[type[Model], str], Q] = field(default_factory=dict, init=False)

    def records[M: Model](self, model: type[M], permission: str) -> QuerySet[M]:
        """Return a queryset of the records of `model` that they may `view`, `change` and so on."""
        return QuerySet[M](model, CTEQuery(model)).filter(self.condition(model, permission))

    def subquery(self, model: type[Model], permission: str) -> SharedSubquery:
        """Return those records for use in a condition. A query that needs them several times writes them once."""
        name = f"{permission}_{model._meta.model_name}"
        records = self.records(model, permission).order_by().values("pk")
        return SharedSubquery(records.query, name, key=(self, model, permission))

    def condition(self, model: type[Model], permission: str) -> Q:
        """Return the condition for those records: `EVERY`, `NONE`, or a `Q` for the database to check."""
        model = model._meta.concrete_model or model  # A proxy has the rules of its original.
        key = model, permission
        if key not in self.conditions:
            definition = self.policy.get(model, NO_RULE)
            admin = "admin" in self.roles
            self.conditions[key] = EVERY if admin else self.evaluate(model, definition, ast.Name(permission))
        return self.conditions[key]

    def evaluate(self, model: type[Model], definition: zed.Definition, expression: ast.expr) -> Q:
        """Return the condition for an expression of the rule, such as `change + viewer + folder->view`.

        `zed` has turned it into a Python syntax tree.
        """
        included, parts = definition.expand(expression)
        options = model._meta
        if any(f"{options.app_label}.{name}_{options.model_name}" in self.permissions for name in included):
            return EVERY

        conditions: list[Q] = []
        wanted: dict[tuple[zed.Relation, type[Model]], set[str]] = defaultdict(set)
        for part in parts:
            match part:
                case ast.BinOp(left, ast.BitAnd(), right):
                    sides = [self.evaluate(model, definition, side) for side in (left, right)]
                    conditions.append(NONE if NONE in sides else sides[0] & sides[1])
                case ast.Name(name):
                    conditions.append(self.held(model, name, definition.relations[name]))
                case ast.Attribute(ast.Name(name), permission):
                    relation = definition.relations[name]
                    for parent in relation.parents(model):
                        wanted[relation, parent].add(permission)
        inherited = ""
        for (relation, parent), permissions in wanted.items():
            for permission in self.widest(parent, permissions):
                if relation.is_inherited(model, expression, permission):
                    inherited = permission
                else:
                    conditions.append(self.linked(model, relation, parent, permission))
        condition = either([without_joins(model, condition) for condition in conditions])
        return self.with_descendants(model, condition, inherited) if inherited else condition

    def with_descendants(self, model: type[Model], condition: Q, permission: str) -> Q:
        """Return the condition for these records of a tree and all below them."""
        if condition in (EVERY, NONE):
            return condition
        records = QuerySet(model, CTEQuery(model)).filter(condition).order_by().values("pk")
        name = f"own_{permission}_{model._meta.model_name}"
        top = SharedSubquery(records.query, name, key=(self, model, permission, "own"))
        return condition | without_joins(model, Q(ancestors__in=top))

    def widest(self, model: type[Model], permissions: set[str]) -> list[str]:
        """Leave out the permissions that another one includes: whoever may change a folder may also view it."""
        definition = self.policy.get(model, NO_RULE)
        included = {name: definition.expand(ast.Name(name))[0] - {name} for name in permissions}
        return sorted(permissions.difference(*included.values()))

    def held(self, model: type[Model], name: str, relation: zed.Relation) -> Q:
        """Return the condition for the records on which they hold a relation: by role or group, field or grant."""
        if relation.holder:
            kind, holder = relation.holder
            holds = holder in (self.roles if kind == "role" else self.groups)
            return relation.where if holds else NONE
        if relation.path:
            holders = self.users if relation.types == ("auth/user",) else self.groups.values()
            return Q(**{f"{relation.path}__in": holders}) & relation.where if holders else NONE
        ids = self.granted.get((ContentType.objects.get_for_model(model).pk, name))
        return NONE if ids is None else Q(pk__in=ids) & relation.where

    def linked(self, model: type[Model], relation: zed.Relation, parent: type[Model], permission: str) -> Q:
        """Return the condition for the records whose relation leads to a `parent` on which they have a permission."""
        parents = self.condition(parent, permission)
        if parents == NONE:
            return NONE
        path, condition = relation.path, relation.where  # This comes first in the SQL, because it is quick to check.
        if relation.is_generic:
            link = zed.field_at(model, relation.path)
            path = link.fk_field
            condition &= Q(**{link.ct_field: ContentType.objects.get_for_model(parent).pk})
        if parents == EVERY:
            return condition & Q(**{f"{path}__isnull": False})
        return condition & Q(**{f"{path}__in": self.subquery(parent, permission)})


def either(conditions: Iterable[Q]) -> Q:
    """Join conditions with OR. `EVERY` is an empty `Q`, which `|` would leave out."""
    if EVERY in conditions:
        return EVERY
    return reduce(or_, [condition for condition in conditions if condition != NONE] or [NONE])


def without_joins(model: type[Model], condition: Q) -> Q:
    """Return the condition as one that needs no join, with a subquery if it takes other tables.

    It is added to a query whose joins are already chosen.
    """
    rows = model._base_manager.filter(condition)
    tables = sum(count > 0 for count in rows.query.alias_refcount.values())
    return Q(pk__in=rows.values("pk")) if tables > 1 else condition


NOBODY = Access()
