from collections.abc import Collection, Iterable
from typing import Any

from django.core.exceptions import FieldError
from django.db import models
from django.db.models import F
from django.db.models.base import ModelBase

from angee.base.fields import VersionField


class StampedQuerySet[M: StampedModel](models.QuerySet[M]):
    """Stamp the rows changed by `update()` and `bulk_update()`."""

    def update(self, **values: Any) -> int:
        fields = {self.model._meta.get_field(name): value for name, value in values.items()}
        if any(isinstance(field, VersionField) for field in fields):
            raise FieldError("A version goes up by itself and cannot be updated.")
        row = self.model()
        stamps = {
            field.name: F(field.name) + 1 if isinstance(field, VersionField) else field.pre_save(row, add=False)
            for field in self.model.auto_now_fields()
        }
        return super().update(**stamps | {field.name: value for field, value in fields.items()})

    def bulk_create(
        self,
        objs: Iterable[M],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_conflicts: bool = False,
        update_fields: Collection[str] | None = None,
        unique_fields: Collection[str] | None = None,
    ) -> list[M]:
        if ignore_conflicts or update_conflicts:
            raise ValueError("Conflict options would skip stamps, versions and computed fields.")
        return super().bulk_create(objs, batch_size)


class StampedModel(models.Model):
    """Fill `auto_now` fields on every write. Django does so only in a full `save()`."""

    objects = StampedQuerySet.as_manager()

    class Meta:
        abstract = True
        base_manager_name = "objects"  # Related managers, such as `folder.notes`, write through it.

    @classmethod
    def auto_now_fields(cls) -> list[models.Field]:
        """Return the fields that change on every write."""
        # A version has no `auto_now`, because the API would then refuse the one that a client opened.
        fields = cls._meta.concrete_fields
        return [field for field in fields if getattr(field, "auto_now", False) or isinstance(field, VersionField)]

    def save_base(
        self,
        raw: bool = False,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        # Not in `save()`: after `only()` or `defer()`, Django chooses `update_fields` there.
        if update_fields is not None:
            update_fields = {*update_fields, *(field.name for field in self.auto_now_fields())}
        super().save_base(raw, force_insert, force_update, using, update_fields)
