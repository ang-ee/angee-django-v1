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
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import PermissionDenied
from django.db import router, transaction
from django.db.models import BooleanField, ExpressionWrapper, Model, Q, QuerySet
from django.db.models.sql import Query

from angee.base import current_user
from angee.base.models import StampedModel
from angee.iam.access import EVERY, NO_RULE, Access, access_of, either
from angee.iam.cte import CTEQuery
from angee.iam.policy import USER, Source

# The records whose method with `@permission_required` is running, as (model, id).
_in_method: ContextVar[frozenset[tuple[type[Model], Any]]] = ContextVar("in_method", default=frozenset())


def in_method(record: Model) -> AbstractContextManager[Any]:
    """Let the block write any field of a record, and records that nobody may write directly."""
    return _in_method.set(_in_method.get() | {(record._meta.concrete_model or type(record), record.pk)})


class Writer:
    """What the current user may write to one model."""

    def __init__(self, access: Access, model: type[Model], using: str) -> None:
        self.access, self.using = access, using
        self.model: type[Model] = model._meta.concrete_model or model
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
        may change it too, because they could also make a new one. Nobody changes a field that they can't see.
        """
        visible = self.access.hidden_fields(self.model).get(field, EVERY)
        if f"change_{field}" in self.rule.permissions:
            return visible & self.condition(f"change_{field}")
        given = self.rule.given_by(self.links[field]) if field in self.links else set()
        enough = either([self.condition("delete"), reduce(and_, map(self.condition, given), EVERY)])
        return visible & self.condition("change") & enough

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

    def hidden_values(self, record: Model) -> dict[str, Any]:
        """Return what the database holds in the fields of this record that the user can't see."""
        loaded = record.__dict__
        columns = {field.name: field.attname for field in self.model._meta.concrete_fields if field.attname in loaded}
        fields = {name: q for name, q in self.access.hidden_fields(self.model).items() if name in columns}
        if not fields:
            return {}
        rows = self.read([record.pk], fields, **{f"may_view_{name}": q for name, q in fields.items()})
        return {columns[name]: row[name] for row in rows.values() for name in fields if not row[f"may_view_{name}"]}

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

    def readable_inputs(self, names: set[str], values: dict[str, Any] | None, query: Query | None) -> Q:
        """An assignment like title=F("body") reads the stored value, so it needs permission to see it.

        In an `update()`, so does an assignment to a hidden field. That one with the stored value isn't a change, so
        it would tell a right guess from a wrong one.
        """
        hidden = self.access.hidden_fields(self.model)
        if not hidden or not values:
            return EVERY
        guessed = names & hidden.keys() if query is not None else set()
        inputs = (
            values[name] if name in values else values.get(self.model._meta.get_field(name).attname) for name in names
        )
        expressions = [value for value in inputs if hasattr(value, "resolve_expression")]
        # Resolve against a copy for aliases and OuterRef. Django still compiles the original assignments.
        source = query.clone() if query is not None else Query(self.model)
        resolved = (value.resolve_expression(source, for_save=True) for value in expressions)
        fields = {col.target.name for col in source._gen_cols(resolved, include_external=True)}
        return reduce(and_, (hidden[name] for name in guessed | fields & hidden.keys()), EVERY)

    def saving_parents(self, record: Model) -> Iterator[AbstractContextManager[None]]:
        """Yield the checks for parents that a new child takes over, as in `Doc(page_ptr=page)` with a stored page.

        Otherwise the child's rule decides about the parent's fields. But it can't give away somebody else's page.
        """
        parents = self.model._meta.all_parents
        if not parents or self.read([] if record.pk is None else [record.pk]):
            return
        for parent in parents:
            above = Writer(self.access, parent, self.using)
            id = parent._meta.pk.value_from_object(record)
            if id is not None and above.read([id]):
                yield above.saving(lambda id=id: [id], values=record.__dict__)

    @contextmanager
    def saving(
        self,
        ids: Callable[[], Collection[Any]],
        fields: Collection[str] | None = None,
        free: Collection[str] = (),
        *,
        values: dict[str, Any] | None = None,
        query: Query | None = None,
    ) -> Iterator[None]:
        """In the caller's transaction, check `change` on stored rows and `add` on new ones.

        Read the ids again after the write, when new records have theirs. The fields a method
        already changed under its own permission are free to save.
        """
        free = set(free)
        names = written_fields(self.model, fields)
        own = {name for name in names if f"change_{name}" in self.rule.permissions}  # These don't need `change`.
        special = own | names & {*self.links, *self.access.hidden_fields(self.model)}
        watched = names if own or free else special
        may_change = {f"may_change_{name}": self.to_change(name) for name in special}
        change = EVERY if self.is_free("change") else self.condition("change")
        questions = {"may_change": change, **may_change}
        if (readable := self.readable_inputs(names, values, query)) != EVERY:
            questions["may_read_inputs"] = readable
        before = self.read(self.to_ask(ids()), watched, lock=True, **questions)
        for row in before.values():
            if not row.get("may_read_inputs", True) or not (own or free or row["may_change"]):
                self.refuse("change")
        yield
        saved = ids()
        if None in saved:  # The database didn't say which records it made, so there is nothing to ask about.
            self.refuse("add")
        if not watched and before.keys() == set(saved):  # There is nothing else to ask.
            return
        add = EVERY if self.is_free("add") else self.condition("add")
        after = self.read(self.to_ask(saved), watched, may_add=add, **may_change)
        for id, row in after.items():
            stored = before.get(id)
            if not stored:
                if not row["may_add"]:
                    self.refuse("add")
                for name in sorted(own - free):
                    if not row[f"may_change_{name}"] and not fills_itself(self.model, name, row[name]):
                        self.refuse("change", name)
                continue
            changed = {name for name in watched if stored[name] != row[name]}
            allowed = "may_change", *(f"may_change_{name}" for name in own)
            if not changed and not free and not any(stored[name] for name in allowed):
                self.refuse("change")
            for name in sorted(changed - free):
                if not stored[f"may_change_{name}" if name in special else "may_change"]:
                    self.refuse("change", name)
                if self.leads_to_record(name) and not row["may_add"]:
                    self.refuse("add")


def writer(model: type[Model], using: str | None = None) -> Writer | None:
    """Return who writes, or None if they may write everything."""
    user = current_user.get_current_user()
    if current_user.in_sudo():
        return None
    assert user is not None  # Only a `sudo` can be without a user.
    access = access_of(user)
    if access.is_admin:
        return None
    return Writer(access.before_writing(model), model, using or router.db_for_write(model))


@contextmanager
def checked_save(record: Model, using: str, fields: Collection[str] | None, free: Collection[str]) -> Iterator[None]:
    """Check one save on the database Django chose for it."""
    if not (user := writer(type(record), using)):
        yield
        return
    with transaction.atomic(using), ExitStack() as checks:
        for parent in user.saving_parents(record):
            checks.enter_context(parent)
        checks.enter_context(user.saving(lambda: [record.pk], fields, free, values=record.__dict__))
        yield


def written_fields(model: type[Model], names: Collection[str] | None) -> set[str]:
    """Return the names of the fields that a write sets, without those that fill themselves in."""
    itself = set(active_resolver.get_computedfields(model))
    if issubclass(model, StampedModel):
        itself |= {field.name for field in model.auto_now_fields()}
    fields = [field for field in model._meta.concrete_fields if not field.primary_key and field.name not in itself]
    return {field.name for field in fields if names is None or field.name in names or field.attname in names}


def fills_itself(model: type[Model], name: str, value: Any) -> bool:
    """Say whether a new record has this value without anyone choosing it: a default, the current user or the time."""
    field: Any = model._meta.get_field(name)
    return getattr(field, "auto_now_add", False) or value == field.pre_save(model(), add=True)


@contextmanager
def checked(
    model: type[Model], permission: str, records: Iterable[Model], using: str, values: dict[str, Any] | None = None
) -> Iterator[list[Any] | None]:
    """Surround a write of many records and yield the ids selected for checking. One refusal stops all of it."""
    if not (user := writer(model, using)):
        yield None
        return
    if permission == "add":
        with user.saving(lambda: [record.pk for record in records]):
            yield None
        return
    assert isinstance(records, QuerySet)
    records._not_support_combined_queries("delete" if permission == "delete" else "update")
    # Django rejects these on the original queryset. Its collector will only see the ids.
    if permission == "delete" and (records._fields is not None or records.query.distinct_fields):
        raise TypeError("Cannot call delete() after values(), values_list() or distinct(*fields).")
    with transaction.atomic(using):
        # By their ids, so that the write can't reach a record that wasn't asked about.
        matching = records.order_by().values_list("pk", flat=True)
        ids = list(matching)
        if permission == "delete":
            if not user.is_free("delete"):
                user.require("delete", user.to_ask(ids))
            with current_user.sudo():  # Django also deletes or empties what depends on them.
                yield ids
        else:
            assert values is not None
            for name in values:
                if model._meta.get_field(name).primary_key:  # type: ignore[union-attr]
                    user.refuse("change", name)  # The records would have other ids afterwards, and escape the check.
            with user.saving(lambda: ids, values.keys(), values=values, query=records.query):
                # Now they are locked. Somebody else may have changed them just before, so that some no longer match.
                yield list(matching.filter(pk__in=ids))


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
    if not action.startswith("pre_") or pk_set == set():
        return
    source = model if reverse else type(instance)
    if not (user := writer(source, using)):
        return
    [field] = [field for field in source._meta.many_to_many if field.remote_field.through is sender]
    ids: Collection[Any] = [instance.pk]
    if reverse and pk_set is None:  # `tag.notes.clear()`
        links = sender._base_manager.using(using).filter(**{field.m2m_reverse_field_name(): instance})  # type: ignore[attr-defined]
        ids = list(links.values_list(field.m2m_field_name(), flat=True))  # type: ignore[attr-defined]
    elif reverse:
        ids = pk_set or ()
    if not user.is_free("change"):
        found = user.read(user.to_ask(ids), may_change=user.to_change(field.name))
        if not all(row["may_change"] for row in found.values()):
            user.refuse("change", field.name)
