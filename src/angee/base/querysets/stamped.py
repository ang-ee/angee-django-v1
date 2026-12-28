from django.core.exceptions import FieldError
from django.db import models

from angee.base.fields import VersionField


class StampedQuerySet(models.QuerySet):
    """Stamp the rows changed by `update()` and `bulk_update()`."""

    def update(self, **values):
        fields = {self.model._meta.get_field(name): value for name, value in values.items()}
        if any(isinstance(field, VersionField) for field in fields):
            raise FieldError("A version goes up by itself and cannot be updated.")
        return super().update(**self.model.update_stamps() | {field.name: value for field, value in fields.items()})

    def bulk_create(self, objs, batch_size=None, ignore_conflicts=False, update_conflicts=False, **kwargs):
        if ignore_conflicts or update_conflicts:
            raise ValueError("Conflict options would skip stamps, versions and computed fields.")
        return super().bulk_create(objs, batch_size, **kwargs)
