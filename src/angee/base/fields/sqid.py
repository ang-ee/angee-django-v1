from django.db.models.lookups import In
from django_sqids import SqidsField


class SqidField(SqidsField):
    """The id shown outside the system, calculated from `id`, such as `notes_note_UkLWZg9D`."""

    def contribute_to_class(self, cls, name):
        self.prefix = f"{cls._meta.app_label}_{cls._meta.model_name}_"
        super().contribute_to_class(cls, name)


@SqidField.register_lookup
class KnownIds(In):
    """Leave out unknown ids. Django reads them as `NULL`, and `exclude()` would then drop rows without a link."""

    def get_prep_lookup(self):
        ids = super().get_prep_lookup()
        return [id for id in ids if id is not None] if self.rhs_is_direct_value() else ids
