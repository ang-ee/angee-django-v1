import ool
from django.db.models import F


class VersionField(ool.VersionField):
    """A version that goes up on every save, `update()` and bulk update."""

    stamped_on_update = True

    def pre_save(self, model_instance, add):
        if model_instance._state.adding and not add:  # `update()` has no row to read the version from.
            return F(self.attname) + 1
        return super().pre_save(model_instance, add)
