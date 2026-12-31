from collections.abc import Collection, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from django.db import models, router, transaction
from django.db.models.base import ModelBase
from django_compose.models import Composable

from angee.base.current_user import get_signed_in_user, sudo
from angee.base.models import BaseModel
from angee.iam import writes
from angee.iam.models.grant import GrantsField
from angee.iam.query import PermissionQuery


class CheckedModel(models.Model):
    """Asks the rules whenever a record is written, or a method with `@permission_required` is called."""

    query_class = PermissionQuery  # What `objects` starts from.
    changed_by_method: Collection[str] = ()  # The next `save()` may write these fields.

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        with self.with_hidden_fields():
            super().save(*args, **kwargs)

    @classmethod
    def checked(
        cls, permission: str, records: Iterable[models.Model], using: str, values: dict[str, Any] | None = None
    ) -> AbstractContextManager[Any]:
        return writes.checked(cls, permission, records, using, values)

    @contextmanager
    def checked_call(self, permission: str) -> Iterator[None]:
        using = self._state.db or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using), self.with_hidden_fields():
            if writer := writes.writer_for(type(self), using):
                writer.require(permission, [self.pk])
            before = self.loaded_values()
            with writes.in_method(self):
                yield
            after = self.loaded_values()
        self.changed_by_method = {name for name in after if name not in before or before[name] != after[name]}

    def loaded_values(self) -> dict[str, Any]:
        values = self.__dict__
        return {field.name: values[field.attname] for field in self._meta.concrete_fields if field.attname in values}

    def save_base(
        self,
        raw: bool = False,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        using = using or router.db_for_write(type(self), instance=self)
        fields = None if update_fields is None else set(update_fields)
        with writes.checked_save(self, using, fields, self.changed_by_method):
            super().save_base(raw, force_insert, force_update, using, fields)
        self.changed_by_method = ()

    def delete(self, using: str | None = None, keep_parents: bool = False) -> tuple[int, dict[str, int]]:
        using = using or router.db_for_write(type(self), instance=self)
        rows = type(self)._base_manager.using(using).filter(pk=self.pk)
        with self.checked("delete", rows, using), GrantsField.keep_parents_of.set(self if keep_parents else None):
            return super().delete(using, keep_parents)

    # A field that the user can't see is empty. Saving must not store that, nor calculate with it.

    @contextmanager
    def with_hidden_fields(self) -> Iterator[None]:
        writer = writes.writer_for(type(self), self._state.db) if self.pk else None
        values = writer.hidden_values(self) if writer else {}
        values = {name: value for name, value in values.items() if self.__dict__[name] is None}
        self.__dict__ |= values
        # `select_related` leaves None for a linked record they can't see. A computed field may need the record.
        links = self._state.fields_cache
        unseen = [field for field in self._meta.concrete_fields if links.get(field.name, self) is None]
        ids = {field.name: self.__dict__.get(field.attname) for field in unseen}
        for field in unseen:
            del links[field.name]
        try:
            yield
        finally:
            links |= {field.name: None for field in unseen if self.__dict__.get(field.attname) == ids[field.name]}
            self.__dict__ |= {name: None for name, value in values.items() if self.__dict__.get(name) == value}

    def full_clean(self, *args: Any, **kwargs: Any) -> None:
        with self.with_hidden_fields():
            super().full_clean(*args, **kwargs)

    def refresh_from_db(self, *args: Any, **kwargs: Any) -> None:
        super().refresh_from_db(*args, **kwargs)  # Django reads everything here.
        if get_signed_in_user() and (writer := writes.writer_for(type(self), self._state.db)):
            self.__dict__ |= dict.fromkeys(writer.hidden_values(self))


class ProtectedModel(CheckedModel, Composable, extends=BaseModel):
    """Extends every model, so that queries leave out what the current user may not view, and every write is checked."""

    grants = GrantsField("iam.Grant")

    class Meta:
        abstract = True

    # Uniqueness counts for everyone, so a duplicate of a hidden record is refused too.
    @sudo
    def validate_unique(self, exclude: Collection[str] | None = None) -> None:
        super().validate_unique(exclude)

    @sudo
    def validate_constraints(self, exclude: Collection[str] | None = None) -> None:
        super().validate_constraints(exclude)
