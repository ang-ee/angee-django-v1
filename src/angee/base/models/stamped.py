from django.db import models

from angee.base.querysets import StampedQuerySet


def stamped(field, *, create_only=False):
    """Fill `field` with the decorated method's result on every save.

    With `create_only`, fill it once, when the row is created without a value.

    A stamp records what happened, such as who saved the row. Use `@computed`
    for a value that can be recalculated from stored data.
    """

    def decorator(method):
        def pre_save(instance, add):
            if not create_only or (add and getattr(instance, field.attname) is None):
                setattr(instance, field.name, method(instance))
            return getattr(instance, field.attname)

        field.editable = False
        field.pre_save = pre_save
        field.stamped_on_update = not create_only
        return field

    return decorator


class StampedModel(models.Model):
    """A model with `@stamped` fields."""

    objects = StampedQuerySet.as_manager()

    class Meta:
        abstract = True
        base_manager_name = "objects"  # Related managers, such as `folder.notes`, write through it.

    @classmethod
    def stamped_fields(cls):
        """Return the fields that are stamped on every save."""
        return [field for field in cls._meta.concrete_fields if getattr(field, "stamped_on_update", False)]

    @classmethod
    def update_stamps(cls):
        """Return the values that `update()` stamps on its rows."""
        row = cls()
        return {field.name: field.pre_save(row, add=False) for field in cls.stamped_fields()}

    def save_base(self, *, update_fields=None, **kwargs):
        # Not in `save()`: after `only()` or `defer()`, Django chooses `update_fields` there.
        if update_fields is not None:
            update_fields = {*update_fields, *(field.name for field in self.stamped_fields())}
        super().save_base(update_fields=update_fields, **kwargs)
