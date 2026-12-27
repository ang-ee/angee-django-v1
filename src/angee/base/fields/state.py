from django_choices_field import TextChoicesField
from django_fsm import FSMFieldDescriptor, FSMFieldMixin


class StateDescriptor(FSMFieldDescriptor):
    """Accept the current state again, so that `full_clean()` works on protected fields."""

    def __set__(self, instance, value):
        state = instance.__dict__
        if self.field.name not in state or state[self.field.name] != value:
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
