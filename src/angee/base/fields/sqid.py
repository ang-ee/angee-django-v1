from django.db.models import Model
from django_sqids import SqidsField


class SqidField(SqidsField):
    """The id shown outside the system, calculated from `id`, such as `notes_note_UkLWZg9D`."""

    def contribute_to_class(self, cls: type[Model], name: str) -> None:  # type: ignore[override]
        self.prefix = f"{cls._meta.app_label}_{cls._meta.model_name}_"
        super().contribute_to_class(cls, name)
