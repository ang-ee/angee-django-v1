from collections.abc import Sequence
from typing import Any

from django.db.models import Choices, Model
from django_choices_field import TextChoicesField
from django_fsm import FSMFieldDescriptor, FSMFieldMixin


class StateDescriptor(FSMFieldDescriptor):
    """Let `full_clean()` set the current state again, and `refresh_from_db()` the stored one."""

    def __set__(self, instance: Model, value: str | int | Choices) -> None:
        values = instance.__dict__
        if "_refreshing" in values or values.get(self.field.name) == value:
            values.pop(self.field.name, None)  # A protected field accepts a value when it has none.
        super().__set__(instance, value)


class StateField(FSMFieldMixin, TextChoicesField):
    """An indexed `TextChoices` field that changes only through `@transition` methods."""

    descriptor_class = StateDescriptor

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("db_index", True)
        kwargs.setdefault("protected", True)
        super().__init__(*args, **kwargs)

    def deconstruct(self) -> tuple[str, str, Sequence[Any], dict[str, Any]]:
        name, path, args, kwargs = super().deconstruct()
        own = {"db_index": self.db_index, "protected": self.protected}  # type: ignore[attr-defined]
        return name, path, args, kwargs | own
