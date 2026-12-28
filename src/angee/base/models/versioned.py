import ool
from django.db.models import F

from angee.base.fields import VersionField
from angee.base.models.stamped import StampedModel


class VersionedMixin(ool.VersionedMixin, StampedModel):
    """Refuse to save over a change the editor has not seen, with `ool.ConcurrentUpdate`.

    Set `version` to the one the editor opened before saving.
    """

    version = VersionField()

    class Meta:
        abstract = True

    @classmethod
    def auto_now_fields(cls):
        return [*super().auto_now_fields(), cls._meta.get_field("version")]

    @classmethod
    def update_stamps(cls):
        return super().update_stamps() | {"version": F("version") + 1}
