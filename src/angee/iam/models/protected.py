from collections.abc import Collection, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from typing import Any

from django.db import models, router, transaction
from django.db.models.base import ModelBase
from django.db.models.fields import NOT_PROVIDED
from django_compose.models import Composable

from angee.base.current_user import sudo
from angee.base.fields import VersionField
from angee.base.models import BaseModel
from angee.iam import writes
from angee.iam.models.grant import GrantsField
from angee.iam.query import PermissionQuery


class AccessControlMixin(models.Model):
    """Applies IAM row filtering and write authorization to a model, and checks `@permission_required` methods."""

    query_class = PermissionQuery  # What `objects` starts from.
    changed_by_method: Collection[str] = ()  # The next `save()` may write these fields.

    class Meta:
        abstract = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        supplied = (
            {field.name for _, field in zip(args, self._meta.concrete_fields, strict=False)} | set(kwargs)
            if kwargs or len(args) != len(self._meta.concrete_fields)
            else None
        )
        super().__init__(*args, **kwargs)
        # Remember defaults Django filled in for unsupplied fields, so creation checks never guess or re-run callables.
        if supplied is None:
            self._defaults_at_init: dict[str, Any] = {}
            return
        self._defaults_at_init = {
            field.name: deepcopy(value) if isinstance(value, (dict, list, set)) else value
            for field in self._meta.concrete_fields
            if field.name not in supplied
            and field.attname not in supplied
            and field.attname in self.__dict__
            and (value := self.__dict__[field.attname]) is not NOT_PROVIDED
        }

    @classmethod
    def checked(
        cls, permission: str, records: Iterable[models.Model], using: str, values: dict[str, Any] | None = None
    ) -> AbstractContextManager[Any]:
        return writes.checked(cls, permission, records, using, values)

    @classmethod
    def check_write(cls, authorizer: Any, ids: Collection[Any], action: str) -> None:
        """Run any model-specific write-authorization check declared on the model."""
        if hasattr(super(), "check_write"):
            super().check_write(authorizer, ids, action)  # type: ignore[misc]

    @contextmanager
    def checked_call(self, permission: str) -> Iterator[None]:
        using = self._state.db or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using):
            if authorizer := writes.authorizer_for(type(self), using):
                authorizer.require(permission, [self.pk])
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
        versions = {
            field.attname: self.__dict__[field.attname]
            for field in self._meta.concrete_fields
            if isinstance(field, VersionField) and field.attname in self.__dict__
        }
        try:
            with writes.checked_save(self, using, fields, self.changed_by_method, raw=raw):
                super().save_base(raw, force_insert, force_update, using, fields)
        except BaseException:
            self.__dict__ |= versions
            raise
        self.changed_by_method = ()

    def delete(self, using: str | None = None, keep_parents: bool = False) -> tuple[int, dict[str, int]]:
        using = using or router.db_for_write(type(self), instance=self)
        rows = type(self)._base_manager.using(using).filter(pk=self.pk)
        with self.checked("delete", rows, using), GrantsField.keep_parents_of.set(self if keep_parents else None):
            return super().delete(using, keep_parents)


class ProtectedModel(AccessControlMixin, Composable, extends=BaseModel):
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
