import ool


class VersionField(ool.VersionField):
    """A version that goes up on every save, `update()` and bulk update."""

    stamped_on_update = True

    def pre_save(self, model_instance, add):
        # Don't load a deferred version: saving must fail without the one that was read.
        return model_instance.__dict__.get(self.attname)
