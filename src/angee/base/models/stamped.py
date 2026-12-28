from django.db import models

from angee.base.querysets import StampedQuerySet


class StampedModel(models.Model):
    """Fill `auto_now` fields on every write. Django does so only in a full `save()`."""

    objects = StampedQuerySet.as_manager()

    class Meta:
        abstract = True
        base_manager_name = "objects"  # Related managers, such as `folder.notes`, write through it.

    @classmethod
    def auto_now_fields(cls):
        """Return the fields that change on every write."""
        return [field for field in cls._meta.concrete_fields if getattr(field, "auto_now", False)]

    @classmethod
    def update_stamps(cls):
        """Return the values that `update()` stamps on its rows."""
        row = cls()
        return {field.name: field.pre_save(row, add=False) for field in cls.auto_now_fields()}

    def save_base(self, *, update_fields=None, **kwargs):
        # Not in `save()`: after `only()` or `defer()`, Django chooses `update_fields` there.
        if update_fields is not None:
            update_fields = {*update_fields, *(field.name for field in self.auto_now_fields())}
        super().save_base(update_fields=update_fields, **kwargs)
