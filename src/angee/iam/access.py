"""Works out what one user may do, from the rules and from what they hold. `User.read_access` reads both."""

import logging
from collections import defaultdict
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from functools import reduce
from operator import and_, or_
from typing import Any

from django.apps import apps
from django.contrib.auth import get_permission_codename
from django.contrib.contenttypes.models import ContentType
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import Model, Q, QuerySet
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from angee.base import current_user
from angee.base.signals import rows_written
from angee.iam.cte import CTEQuery, SharedSubquery
from angee.iam.policy import ADMIN, ANY, SELF, SYSTEM, Definition, Policy, Relation, Source

logger = logging.getLogger(__name__)

EVERY = Q()  # No filter.
NONE = Q(pk__in=[])  # Django then doesn't ask the database at all.
NO_RULE = Definition("", relations={}, permissions={})

type Ids = Collection[int] | QuerySet[Any]


def permission_name(model: type[Model], action: str) -> str:
    return f"{model._meta.app_label}.{get_permission_codename(action, model._meta)}"


def current_access() -> Access:
    """Return what the current code may do: what its user may, or everything inside `sudo`."""
    user = current_user.get_current_user()
    if current_user.in_sudo():
        return EVERYTHING
    assert user is not None  # Only a `sudo` can be without a user.
    return access_of(user)


def access_of(user: current_user.User) -> Access:
    """Return what the user may do, read once per block of `user_context`: a request, or an operation on a WebSocket."""
    if not user.is_active:  # An anonymous visitor isn't either.
        return NOBODY
    cache = current_user.cache().setdefault(Access, {})
    access: Access | None
    access, hooks = cache.get(user.pk, (None, None))
    # A rollback may undo a change to access. Django then replaces its list of `on_commit` hooks, which tells us.
    if access is None or hooks is not None and any(conn.run_on_commit is not saved for conn, saved in hooks):
        access = user.read_access()  # type: ignore[attr-defined]  # `iam.User` has it.
        changed = [
            (conn, conn.run_on_commit)
            for conn in connections.all(initialized_only=True)
            if changed_in_this_transaction(conn)
        ]
        cache[user.pk] = access, changed or None
    return access


@receiver([post_save, post_delete, m2m_changed, rows_written])
def forget_access(sender: type[Model], using: str = DEFAULT_DB_ALIAS, **kwargs: Any) -> None:
    """Read the access again at the next query, after a change to users, groups, roles, rules or grants."""
    models = sender._meta.concrete_model or sender, *sender._meta.all_parents  # The sender may be a proxy or a child.
    if any(model._meta.app_label in ("auth", "iam") for model in models):
        current_user.forget(Access)
        conn = connections[using]
        conn.access_changed_in = conn.atomic_blocks[:1]  # type: ignore[attr-defined]


def changed_in_this_transaction(conn: BaseDatabaseWrapper) -> bool:
    """Say whether access changed since the outermost `atomic` began, which stands for the transaction."""
    return conn.in_atomic_block and conn.atomic_blocks[:1] == getattr(conn, "access_changed_in", None)


@dataclass(eq=False)
class Access:
    """What one user holds, and what that allows. It reads nothing itself: `User.read_access` does."""

    policy: Policy = field(default_factory=Policy)
    users: list[int] = field(default_factory=list)  # The id of the user, in a list because `NOBODY` has none.
    groups: set[str] = field(default_factory=set)
    permissions: set[str] = field(default_factory=set)  # Django's own, such as "notes.view_note", for every record.
    # Where they have which role, as {(content type, role): ids}. Without a content type, it is on the whole system.
    roles: dict[tuple[int | None, str], list[Ids]] = field(default_factory=dict)
    expanded: bool = field(default=False, repr=False)
    conditions: dict[tuple[type[Model], str], Q] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        """Add the roles that theirs imply, on the same records."""
        if self.expanded:
            return
        given, self.roles = self.roles, defaultdict(list)
        for (kind, role), records in given.items():
            for name in self.policy.with_implied(role):
                self.roles[kind, name] += records
        self.expanded = True

    @property
    def is_admin(self) -> bool:
        return (None, ADMIN) in self.roles

    def holds_role(self, model: type[Model], pk: Any, role: str) -> bool:
        """Say whether the user already holds `role` on this record, or everywhere."""
        if (None, role) in self.roles:
            return True
        kind = ContentType.objects.get_for_model(model).pk
        for ids in self.roles.get((kind, role), ()):
            if isinstance(ids, QuerySet):
                if ids.filter(object_id=pk).exists():
                    return True
            elif pk in ids:
                return True
        return False

    def before_writing(self, model: type[Model]) -> Access:
        """Return the access to ask while records of `model` are written.

        Whoever has many grants has the ids of their records as a query. A new grant would be in it, and so allow
        itself. So read each matching query once before the write.
        """
        queries = {
            id(ids): ids
            for records in self.roles.values()
            for ids in records
            if isinstance(ids, QuerySet) and ids.model is model
        }
        if not queries:
            return self
        snapshots = {key: set(qs.values_list("object_id", flat=True)) for key, qs in queries.items()}
        roles: dict[tuple[int | None, str], list[Ids]] = {
            place: [snapshots.get(id(ids), ids) for ids in records] for place, records in self.roles.items()
        }
        return Access(
            policy=self.policy,
            users=self.users,
            groups=self.groups,
            permissions=self.permissions,
            roles=roles,
            expanded=True,
        )

    def rule_permissions(self, app_label: str | None = None) -> Iterator[str]:
        """Yield the permissions the rules give on every record of a model, or of one app."""
        try:
            models = apps.get_app_config(app_label).get_models() if app_label is not None else apps.get_models()
        except LookupError:
            return
        for model in models:
            # A proxy can be asked under either name, e.g. auth.view_group and iam.view_group.
            rule = self.policy.by_model.get(model._meta.concrete_model, NO_RULE)
            for name in rule.permissions:
                if self.condition(model, name) == EVERY:
                    yield permission_name(model, name)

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
        if self.is_admin:  # `system->admin` is one way to get every permission.
            return EVERY
        if key not in self.conditions:
            try:
                self.conditions[key] = self.evaluate(model, permission)
                model._base_manager.filter(self.conditions[key])  # Raises an error if a field is gone.
            except Exception:  # Whatever is wrong with a rule, it must not give access, nor stop everything else.
                logger.exception("The rule for %s can't be used, so nobody may %s.", model._meta.label, permission)
                self.conditions[key] = NONE
        return self.conditions[key]

    def evaluate(self, model: type[Model], permission: str) -> Q:
        """Return the condition for a permission, such as `view = change + viewer + folder->view`."""
        definition = self.policy.by_model.get(model, NO_RULE)
        included, ways = definition.expand(permission)
        if any(permission_name(model, name) in self.permissions for name in included):
            return EVERY

        conditions: list[Q] = []
        links: dict[tuple[str, tuple[str, ...]], set[str]] = defaultdict(set)
        inherits = False
        for way in ways:
            match [part for part in way if definition.is_link(part)]:
                case [link]:
                    name, _, wanted = link.partition("->")
                    links[name, tuple(part for part in way if part != link)].add(wanted)
                case _:
                    conditions.append(self.all_of(model, definition, way))
        for (name, others), permissions in links.items():
            relation, when = definition.relations[name], self.all_of(model, definition, others)
            for parent in relation.parents(model):
                for wanted in self.widest(parent, permissions):
                    if not others and relation.is_inherited(model, permission, wanted):
                        inherits = True
                    elif NONE not in (when, linked := self.linked(model, relation, parent, wanted)):
                        conditions.append(when & without_joins(model, linked))
        condition = either(conditions)
        return self.with_descendants(model, condition, permission) if inherits else condition

    def all_of(self, model: type[Model], definition: Definition, parts: Collection[str]) -> Q:
        """Return the condition for several parts of a permission together: `folder->view & published`."""
        conditions = [without_joins(model, self.follow(model, definition, part)) for part in parts]
        return NONE if NONE in conditions else reduce(and_, conditions, EVERY)

    def follow(self, model: type[Model], definition: Definition, part: str) -> Q:
        """Return the condition for one part of a permission: `viewer`, `change` or `folder->view`."""
        name, _, permission = part.partition("->")
        if name in definition.permissions:
            return self.evaluate(model, name)
        if name == SELF:
            return Q(pk__in=self.users)
        relation = definition.relations[name]
        if relation.source is Source.SYSTEM:
            return EVERY if (None, f"{SYSTEM}#{permission}") in self.roles else NONE
        if permission:
            return either([self.linked(model, relation, parent, permission) for parent in relation.parents(model)])
        match relation.source:
            case Source.FIELD:
                return Q(**{f"{name}__in": self.users})
            case Source.ROLE:
                return self.with_role(model, f"{definition.name}#{name}")
            case Source.GROUP:
                return EVERY if name in self.groups else NONE
            case Source.EVERYONE if relation.caveat:
                caveat = self.policy.caveats.get(relation.caveat)
                return caveat.q if caveat else NONE
            case Source.EVERYONE:
                return EVERY

    def with_role(self, model: type[Model], role: str) -> Q:
        """Return the condition for the records on which they have a role."""
        if (None, role) in self.roles:
            return EVERY
        type = ContentType.objects.get_for_model(model).pk
        return either([Q(pk__in=ids) for ids in self.roles.get((type, role), ())])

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
        definition = self.policy.by_model.get(model, NO_RULE)
        included = {name: definition.expand(name)[0] - {name} for name in permissions}
        return sorted(permissions.difference(*included.values()))

    def linked(self, model: type[Model], relation: Relation, parent: type[Model], permission: str) -> Q:
        """Return the condition for the records whose relation leads to a `parent` on which they have a permission."""
        parents = self.condition(parent, permission)
        if parents == NONE:
            return NONE
        path, condition = relation.name, EVERY
        if relation.types == [ANY]:
            link: Any = model._meta.get_field(relation.name)
            path, condition = link.fk_field, Q(**{link.ct_field: ContentType.objects.get_for_model(parent).pk})
        if parents == EVERY:
            return condition & Q(**{f"{path}__isnull": False})
        return condition & Q(**{f"{path}__in": self.subquery(parent, permission)})


def either(conditions: Collection[Q]) -> Q:
    """Join conditions with OR. `EVERY` is an empty `Q`, which `|` would leave out."""
    if EVERY in conditions:
        return EVERY
    return reduce(or_, [condition for condition in conditions if condition != NONE] or [NONE])


def without_joins(model: type[Model], condition: Q) -> Q:
    """Return the condition as one that needs no join, with a subquery if it takes other tables.

    It is added to a query whose joins are already chosen.
    """
    if condition in (EVERY, NONE):
        return condition
    rows = model._base_manager.filter(condition)
    tables = sum(count > 0 for count in rows.query.alias_refcount.values())
    return Q(pk__in=rows.values("pk")) if tables > 1 else condition


NOBODY = Access()
EVERYTHING = Access(roles={(None, ADMIN): []}, expanded=True)
