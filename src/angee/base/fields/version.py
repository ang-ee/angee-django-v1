import ool
from django.db.models import Model


class VersionField(ool.VersionField):
    """A version that goes up on every save, `update()` and bulk update."""

    def pre_save(self, model_instance: Model, add: bool) -> int | None:
        # Don't load a deferred version: saving must fail without the one that was read.
        return model_instance.__dict__.get(self.attname)
