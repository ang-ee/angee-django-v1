from django_choices_field import TextChoicesField
from django_fsm import FSMFieldDescriptor, FSMFieldMixin


class StateDescriptor(FSMFieldDescriptor):
    """Let `full_clean()` set the current state again, and `refresh_from_db()` the stored one."""

    def __set__(self, instance, value):
        values = instance.__dict__
        if "_refreshing" in values or values.get(self.field.name) == value:
            values.pop(self.field.name, None)  # A protected field accepts a value when it has none.
        super().__set__(instance, value)


class StateField(FSMFieldMixin, TextChoicesField):
    """An indexed `TextChoices` field that changes only through `@transition` methods."""

    descriptor_class = StateDescriptor

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("db_index", True)
        kwargs.setdefault("protected", True)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, kwargs | {"db_index": self.db_index, "protected": self.protected}
