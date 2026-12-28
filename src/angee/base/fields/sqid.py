from django_sqids import SqidsField


class SqidField(SqidsField):
    """The id shown outside the system, calculated from `id`, such as `note_UkLWZg9D`."""

    def contribute_to_class(self, cls, name):
        self.prefix = f"{cls._meta.model_name}_"
        super().contribute_to_class(cls, name)

    def from_db_value(self, value, *args):
        return None if value is None else super().from_db_value(value, *args)
