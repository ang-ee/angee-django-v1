"""Asks the rules about every write: about the stored records before it, and about the new ones after it.

What changed is found by comparing what the database holds before and after. So it doesn't matter how a value was set:
on the record, with `F()`, or by the database itself.
"""

from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar
from functools import reduce
from operator import and_
from typing import Any

from computedfields.resolver import active_resolver
from django.apps import apps
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import PermissionDenied
from django.db import router, transaction
from django.db.models import BooleanField, ExpressionWrapper, Model, Q, QuerySet
from django.db.models.expressions import DatabaseDefault
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from angee.base import current_user
from angee.base.fields import CurrentUserField
from angee.base.models.stamped import auto_now_fields
from angee.iam.access import EVERY, NO_RULE, UserAccess, current_access, either
from angee.iam.cte import CTEQuery
from angee.iam.policy import USER, Source, concrete_model
from angee.iam.query import protected_models

# The records whose method with `@permission_required` is running, as (model, id).
_in_method: ContextVar[frozenset[tuple[type[Model], Any]]] = ContextVar("in_method", default=frozenset())


def in_method(record: Model) -> AbstractContextManager[Any]:
    """Let the block write any field of a record, and records that nobody may write directly."""
    return _in_method.set(_in_method.get() | {(concrete_model(type(record)), record.pk)})


class WriteAuthorizer:
    """Checks permissions before and after writes to one model."""

    def __init__(self, access: UserAccess, model: type[Model], using: str) -> None:
        self.access, self.using = access, using
        self.model: type[Model] = concrete_model(model)
        self.rule = access.policy.by_model.get(self.model, NO_RULE)
        # The fields that give access to users or lead to the records that do, with the name of their relation.
        self.links: dict[str, str] = {}
        for relation in self.rule.relations.values():
            if relation.source is Source.FIELD:
                field: Any = self.model._meta.get_field(relation.name)
                generic = isinstance(field, GenericForeignKey)
                names = (field.ct_field, field.fk_field) if generic else (relation.name,)
                self.links |= dict.fromkeys(names, relation.name)

    def to_change(self, field: str) -> Q:
        """Return the condition on a stored record for changing one of its fields.

        A field that gives access, such as `owner` or `folder`, needs all that it gives. Whoever may delete the record
        may change it too, because they could also make a new one.
        """
        if f"change_{field}" in self.rule.permissions:
            return self.condition(f"change_{field}")
        given = self.rule.given_by(self.links[field]) if field in self.links else set()
        enough = either([self.condition("delete"), reduce(and_, map(self.condition, given), EVERY)])
        return self.condition("change") & enough

    def leads_to_record(self, field: str) -> bool:
        """Say whether a field leads to a record that gives access, such as `folder`."""
        return field in self.links and self.rule.relations[self.links[field]].types != [USER]

    def condition(self, permission: str) -> Q:
        return self.access.condition(self.model, permission)

    def is_free(self, permission: str) -> bool:
        """Say whether a method is running, and nobody may do this without one. So it can write a log, for example."""
        return bool(_in_method.get()) and not self.rule.permissions.get(permission)

    def to_ask(self, ids: Iterable[Any]) -> list[Any]:
        """Leave out the records that a running method may change, and new ones without an id."""
        return [id for id in ids if id is not None and (self.model, id) not in _in_method.get()]

    def read(
        self, ids: Collection[Any], fields: Iterable[str] = (), lock: bool = False, **questions: Q
    ) -> dict[Any, dict[str, Any]]:
        """Return some fields of these records, and for each question whether it holds, as {id: {name: value}}."""
        if not ids:
            return {}
        rows = QuerySet(self.model, CTEQuery(self.model), self.using).filter(pk__in=ids).order_by()
        answers = {name: ExpressionWrapper(q, BooleanField()) for name, q in questions.items()}
        if lock:
            rows = rows.select_for_update(of=("self",), no_key=True)
        return {row["pk"]: row for row in rows.annotate(**answers).values("pk", *fields, *answers)}

    def require(self, permission: str, ids: Collection[Any]) -> None:
        """Raise `PermissionDenied` unless the user has a permission on all of these stored records."""
        if ids and self.condition(permission) != EVERY:
            found = self.read(ids, lock=True, may_do=self.condition(permission))
            if not all(found.get(id, {}).get("may_do") for id in ids):
                self.refuse(permission)

    def refuse(self, permission: str, field: str = "") -> None:
        options = self.model._meta
        if field:
            name = str(options.get_field(field).verbose_name)  # type: ignore[union-attr]
            raise PermissionDenied(f"You may not change the {name} of this {options.verbose_name}.")
        raise PermissionDenied(f"You may not {permission.replace('_', ' ')} this {options.verbose_name}.")

    def check_model_write(self, ids: Collection[Any], action: str) -> None:
        """Run any model-specific write-authorization check declared via `check_write`."""
        if ids and (check := getattr(self.model, "check_write", None)):
            check(self, ids, action)

    def saving_parents(
        self, record: Model, raw: bool = False, fields: Collection[str] | None = None
    ) -> Iterator[AbstractContextManager[None]]:
        """Yield checks for parent records that a child takes over, matching Django's `Model._save_parents`.

        Otherwise the child's rule decides about the parent's fields. But a child can't take over somebody else's
        existing parent record.
        """
        if raw or not self.model._meta.parents:
            return
        targets = parent_targets(self.model, record)
        owned: dict[str, Any] | None = None
        if record.pk is not None:
            owned = (
                self.model._base_manager.using(self.using)
                .filter(pk=record.pk)
                .values(*(path for _, path in targets.values()))
                .first()
            )
        for parent, (pk, path) in targets.items():
            if pk is None or owned is not None and owned[path] == pk:
                continue
            above = WriteAuthorizer(self.access, parent, self.using)
            if above.read([pk]):
                if not above.is_free("change"):
                    above.require("change", [pk])
                yield above.saving(lambda id=pk: [id], fields)

    @contextmanager
    def saving(
        self,
        ids: Callable[[], Collection[Any]],
        fields: Collection[str] | None = None,
        by_method: Collection[str] = (),
        records: Collection[Model] = (),
    ) -> Iterator[None]:
        """Ask for `change` on the stored records before a write, and for `add` on the new ones after it.

        `ids` is called twice, because a new record has no id before. The fields in `by_method` need no permission: a
        method with `@permission_required` has set them. The caller opens the transaction.
        """
        by_method = set(by_method)
        written = written_fields(self.model, fields)
        # `change_title` counts instead of `change`. A link needs more than `change`.
        own_permission = {name for name in written if f"change_{name}" in self.rule.permissions}
        separate = own_permission | written & self.links.keys()
        may_change = {f"may_change_{name}": self.to_change(name) for name in separate}
        # If a field can do without `change`, it matters which of all the others really changed.
        needs_change = not own_permission and not by_method
        compared = separate if needs_change else written

        # Capture untouched `db_default` sentinels before Django's save replaces them with database values.
        db_defaults: dict[int, set[str]] = {}
        for record in records:
            defaults = getattr(record, "_defaults_at_init", {})
            untouched = {
                name
                for name in own_permission - by_method
                if isinstance(defaults.get(name), DatabaseDefault)
                and isinstance(record.__dict__.get(self.model._meta.get_field(name).attname), DatabaseDefault)
            }
            if untouched:
                db_defaults[id(record)] = untouched

        change = EVERY if self.is_free("change") else self.condition("change")
        before = self.read(self.to_ask(ids()), compared, lock=True, may_change=change, **may_change)
        if needs_change and not all(old["may_change"] for old in before.values()):
            self.refuse("change")
        yield
        saved = ids()
        if None in saved:  # The database didn't say which records it made, so there is nothing to ask about.
            self.refuse("add")
        to_check = self.to_ask(saved)
        if not compared and before.keys() == set(saved):  # There is nothing else to ask.
            self.check_model_write(to_check, "change")
            return
        records_by_pk = {record.pk: record for record in records if record.pk is not None}
        added: list[Any] = []
        changed_ids: list[Any] = []
        add = EVERY if self.is_free("add") else self.condition("add")
        for pk, new in self.read(to_check, compared, may_add=add, **may_change).items():
            if not (old := before.get(pk)):
                added.append(pk)
                if not new["may_add"]:
                    self.refuse("add")
                record = records_by_pk.get(pk)
                untouched = db_defaults.get(id(record), ()) if record is not None else ()
                for name in sorted(own_permission - by_method):
                    if not new[f"may_change_{name}"] and not is_default_on_create(
                        self.model, name, new[name], record, untouched
                    ):
                        self.refuse("change", name)
                continue
            changed_ids.append(pk)
            changed = {name for name in compared if old[name] != new[name]} - by_method
            enough = "may_change", *(f"may_change_{name}" for name in own_permission)
            if not changed and not by_method and not any(old[answer] for answer in enough):
                self.refuse("change")
            for name in sorted(changed):
                if not old.get(f"may_change_{name}", old["may_change"]):
                    self.refuse("change", name)
                if self.leads_to_record(name) and not new["may_add"]:
                    self.refuse("add")
        self.check_model_write(added, "add")
        self.check_model_write(changed_ids, "change")


def parent_targets(model: type[Model], record: Model) -> dict[type[Model], tuple[Any, str]]:
    """Return `{parent: (target_pk, db_path)}` matching Django's `Model._save_parents`."""
    pks: dict[type[Model], Any] = {}
    paths: dict[type[Model], str] = {}

    def walk(cls: type[Model], prefix: str) -> None:
        for parent, field in cls._meta.parents.items():
            if field is None:
                continue
            pk = pks.get(parent)
            if pk is None:
                pk = getattr(record, parent._meta.pk.attname)
            if pk is None:
                pk = pks.get(cls) if field is cls._meta.pk else getattr(record, field.attname)
            if pk is None:
                pk = getattr(record, field.attname)
            path = f"{prefix}{field.attname}"
            if parent not in pks:
                pks[parent] = pk
                paths[parent] = path
                walk(parent, f"{prefix}{field.name}__")
            elif pks[parent] is None and pk is not None:
                pks[parent] = pk

    walk(model, "")
    return {parent: (pks[parent], paths[parent]) for parent in pks}


def authorizer_for(model: type[Model], using: str | None = None) -> WriteAuthorizer | None:
    """Return what limits the writes of the current user, or None if nothing does."""
    access = current_access()
    if access.is_admin:
        return None
    return WriteAuthorizer(access.before_writing(model), model, using or router.db_for_write(model))


@contextmanager
def checked_save(
    record: Model,
    using: str,
    fields: Collection[str] | None,
    by_method: Collection[str],
    *,
    raw: bool = False,
) -> Iterator[None]:
    """Check one save on the database Django chose for it."""
    if not (authorizer := authorizer_for(type(record), using)):
        yield
        return
    with transaction.atomic(using), ExitStack() as checks:
        for parent in authorizer.saving_parents(record, raw=raw, fields=fields):
            checks.enter_context(parent)
        checks.enter_context(authorizer.saving(lambda: [record.pk], fields, by_method, [record]))
        yield


def written_fields(model: type[Model], names: Collection[str] | None) -> set[str]:
    """Return the names of the fields that a write sets, without those that fill themselves in."""
    itself = {*active_resolver.get_computedfields(model), *(field.name for field in auto_now_fields(model))}
    fields = [field for field in model._meta.concrete_fields if not field.primary_key and field.name not in itself]
    return {field.name for field in fields if names is None or field.name in names or field.attname in names}


def is_default_on_create(
    model: type[Model],
    name: str,
    value: Any,
    record: Model | None = None,
    untouched_db_defaults: Collection[str] = (),
) -> bool:
    """Say whether a new record's field holds its untouched default, without running any callables."""
    field: Any = model._meta.get_field(name)
    if isinstance(field, CurrentUserField):
        user = current_user.get_signed_in_user()
        return bool(value == (user.pk if user else None))
    if getattr(field, "auto_now_add", False) or name in untouched_db_defaults:
        return True
    if record is not None and name in (defaults := getattr(record, "_defaults_at_init", {})):
        initial = defaults[name]
        return bool(value == (initial.pk if isinstance(initial, Model) else initial))
    if field.has_default() and callable(field.default):
        if field.default is dict:
            return bool(value == {})
        if field.default is list:
            return bool(value == [])
        return False
    default = field.get_default()
    return bool(value == (default.pk if isinstance(default, Model) else default))


@contextmanager
def checked(
    model: type[Model], permission: str, records: Iterable[Model], using: str, values: dict[str, Any] | None = None
) -> Iterator[Any]:
    """Surround a write of many records, and yield those to write. One refusal stops all of it."""
    if not (authorizer := authorizer_for(model, using)):
        yield records
        return
    if permission == "add":
        batch = list(records)
        with authorizer.saving(lambda: [record.pk for record in batch], records=batch):
            yield batch
        return
    assert isinstance(records, QuerySet)
    records._not_support_combined_queries("delete" if permission == "delete" else "update")
    # Django refuses this too, but won't see the original queryset.
    if permission == "delete" and (records._fields is not None or records.query.distinct_fields):
        raise TypeError("Cannot call delete() after values(), values_list() or distinct(*fields).")
    with transaction.atomic(using):
        # By their ids, so that the write can't reach a record that wasn't asked about.
        matching = records.order_by().values_list("pk", flat=True)
        ids = list(matching)
        if permission == "delete":
            to_delete = authorizer.to_ask(ids)
            if not authorizer.is_free("delete"):
                authorizer.require("delete", to_delete)
            authorizer.check_model_write(to_delete, "delete")
            with current_user.sudo():  # Django also deletes or empties what depends on them.
                yield model._base_manager.using(using).filter(pk__in=ids)
            return
        assert values is not None
        for name in values:
            if model._meta.get_field(name).primary_key:  # type: ignore[union-attr]
                authorizer.refuse("change", name)  # The records would have other ids afterwards, and escape the check.
        with authorizer.saving(lambda: ids, values.keys()):
            # Now they are locked. Somebody else may have changed them just before, so that some no longer match.
            # Filtering `pk__in=ids` inside a window query would shrink the window frame and alter rankings.
            if matching.query.where.contains_over_clause:
                locked = set(ids)
                still = [pk for pk in matching.all() if pk in locked]
            else:
                still = list(matching.filter(pk__in=ids))
            # Update only the locked ids while keeping annotations for expressions such as `update(title=F("alias"))`.
            rows = records.all()
            rows.query.clear_where()
            rows.query.reset_refcounts({})
            rows.query.add_filter("pk__in", still)
            yield rows


@receiver(m2m_changed)
def check_links(
    sender: type[Model],
    instance: Model,
    action: str,
    reverse: bool,
    model: type[Model],
    pk_set: set[Any] | None,
    using: str,
    **kwargs: Any,
) -> None:
    """Changing a many-to-many field changes the record that has the field, whichever side it is done from."""
    source = model if reverse else type(instance)
    # Skip historical migration models and ordinary Django models outside IAM.
    if source._meta.apps is not apps or source._meta.db_table not in protected_models():
        return
    fields = [field for field in source._meta.many_to_many if field.remote_field.through is sender]
    # A `through` model of your own has a rule of its own.
    if not action.startswith("pre_") or pk_set == set() or not fields or not sender._meta.auto_created:
        return
    if not (authorizer := authorizer_for(source, using)):
        return
    [field] = fields
    ids: Collection[Any] = [instance.pk]
    if reverse and pk_set is None:  # `tag.notes.clear()`
        links = sender._base_manager.using(using).filter(**{field.m2m_reverse_field_name(): instance})  # type: ignore[attr-defined]
        ids = list(links.values_list(field.m2m_field_name(), flat=True))  # type: ignore[attr-defined]
    elif reverse:
        ids = pk_set or ()
    if not authorizer.is_free("change"):
        found = authorizer.read(authorizer.to_ask(ids), may_change=authorizer.to_change(field.name))
        if not all(row["may_change"] for row in found.values()):
            authorizer.refuse("change", field.name)
