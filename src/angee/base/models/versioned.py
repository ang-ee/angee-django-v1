import ool

from angee.base.fields import VersionField
from angee.base.models.stamped import StampedModel


class VersionedMixin(ool.VersionedMixin, StampedModel):
    """Refuse to save over a change the editor has not seen, with `ool.ConcurrentUpdate`.

    Set `version` to the one the editor opened before saving.
    """

    version = VersionField()

    class Meta:
        abstract = True
