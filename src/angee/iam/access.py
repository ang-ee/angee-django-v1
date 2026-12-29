"""What one user may do, worked out from the rules, roles and grants in the database."""

import ast
from collections import defaultdict
from functools import reduce
from operator import or_

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models import Count, Q, QuerySet
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from angee.base import current_user
from angee.base.signals import rows_written
from angee.iam import zed
from angee.iam.cte import RecordsQuery
from angee.iam.models import Grant, Role, Rule

EVERY = Q()  # No filter.
NONE = Q(pk__in=[])  # Django then doesn't ask the database at all.
MANY = 1000  # With more grants of one relation than this, their ids stay in the database.
NO_RULE = zed.Definition(relations={}, permissions={})


def access_of(user):
    """Return the user's access, read once per block of `override`: a request, or an operation on a WebSocket."""
    cache = current_user.cache().setdefault("access", {})
    access, hooks = cache.get(user.pk, (None, None))
    # A rollback may undo a change to access. Django then replaces its list of `on_commit` hooks, which tells us.
    if access is None or hooks is not None and hooks is not connection.run_on_commit:
        access = Access(user)
        cache[user.pk] = access, connection.run_on_commit if changed_in_this_transaction() else None
    return access


@receiver([post_save, post_delete, m2m_changed, rows_written])
def forget_access(sender, **kwargs):
    """Read the access again after a change to users, groups, roles, rules or grants."""
    if sender._meta.app_label in ("auth", "iam"):
        current_user.forget("access")
        connection.access_changed_in = connection.atomic_blocks[:1]


def changed_in_this_transaction():
    """Say whether access changed since the outermost `atomic` began, which stands for the transaction."""
    return connection.in_atomic_block and connection.atomic_blocks[:1] == getattr(connection, "access_changed_in", None)


class Access:
    """Reads everything about the user at once, so that a question about a whole model needs no query."""

    def __init__(self, user):
        self.users = [user.pk] if user.is_active else []  # A list, because `user=None` would mean "no user".
        self.policy = {zed.model_of(type): definition for type, definition in Rule.policy().items()}
        self.groups = dict(Group.objects.filter(user__in=self.users).values_list("name", "pk"))
        self.roles = dict(Role.held_by(self.users).values_list("name", "pk"))
        # Django's permissions, such as `notes.view_note`. Each covers every record of a model.
        own = Q(pk__in=Permission.objects.filter(user__in=self.users))
        held = own | Q(group__in=self.groups.values()) | Q(roles__in=self.roles.values())
        permissions = Permission.objects.filter(held).values_list("content_type__app_label", "codename")
        self.permissions = {f"{app}.{codename}" for app, codename in permissions}
        self.granted = self.read_grants()
        self.conditions = {}

    def read_grants(self):
        """Return the ids of the records granted to them, for each content type and relation."""
        grants = Grant.unfiltered.filter(Q(user__in=self.users) | Q(group__in=self.groups.values()))
        granted = defaultdict(set)
        few = Q()
        for type, relation, count in grants.values_list("content_type", "relation").annotate(Count("pk")):
            kind = Q(content_type=type, relation=relation)
            if count > MANY:
                granted[type, relation] = grants.filter(kind).values("object_id")
            else:
                few |= kind
        if few:
            for type, relation, id in grants.filter(few).values_list("content_type", "relation", "object_id"):
                granted[type, relation].add(id)
        return dict(granted)

    def records(self, model, permission):
        """Return a queryset of the records of `model` that they may `view`, `change` and so on."""
        return QuerySet(model, RecordsQuery(model, self, permission))

    def condition(self, model, permission):
        """Return the condition for those records: `EVERY`, `NONE`, or a `Q` for the database to check."""
        model = model._meta.concrete_model  # A proxy has the rules of its original.
        key = model, permission
        if key not in self.conditions:
            definition = self.policy.get(model, NO_RULE)
            admin = "admin" in self.roles
            self.conditions[key] = EVERY if admin else self.evaluate(model, definition, ast.Name(permission))
        return self.conditions[key]

    def evaluate(self, model, definition, expression):
        """Return the condition for an expression of the rule, such as `change + viewer + folder->view`.

        `zed` has turned it into a Python syntax tree.
        """
        included, parts = definition.expand(expression)
        options = model._meta
        if any(f"{options.app_label}.{name}_{options.model_name}" in self.permissions for name in included):
            return EVERY

        conditions, wanted = [], defaultdict(set)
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
        for (relation, parent), permissions in wanted.items():
            for permission in self.widest(parent, permissions):
                conditions.append(self.linked(model, relation, parent, permission))
        return either([without_joins(model, condition) for condition in conditions])

    def widest(self, model, permissions):
        """Leave out the permissions that another one includes: whoever may change a folder may also view it."""
        definition = self.policy.get(model, NO_RULE)
        included = {name: definition.expand(ast.Name(name))[0] - {name} for name in permissions}
        return sorted(permissions.difference(*included.values()))

    def held(self, model, name, relation):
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

    def linked(self, model, relation, parent, permission):
        """Return the condition for the records whose relation leads to a `parent` on which they have a permission."""
        parents = self.condition(parent, permission)
        if parents == NONE:
            return NONE
        path, condition = relation.path, relation.where  # This comes first in the SQL, because it is quick to check.
        if relation.is_generic:
            link = model._meta.get_field(relation.path)
            path = link.fk_field
            condition &= Q(**{link.ct_field: ContentType.objects.get_for_model(parent).pk})
        if parents == EVERY:
            return condition & Q(**{f"{path}__isnull": False})
        return condition & Q(**{f"{path}__in": self.records(parent, permission)})


def either(conditions):
    """Join conditions with OR. `EVERY` is an empty `Q`, which `|` would leave out."""
    if EVERY in conditions:
        return EVERY
    return reduce(or_, [condition for condition in conditions if condition != NONE] or [NONE])


def without_joins(model, condition):
    """Return the condition as one that needs no join, with a subquery if it takes other tables.

    It is added to a query whose joins are already chosen.
    """
    rows = model._base_manager.filter(condition)
    tables = sum(count > 0 for count in rows.query.alias_refcount.values())
    return Q(pk__in=rows.values("pk")) if tables > 1 else condition
