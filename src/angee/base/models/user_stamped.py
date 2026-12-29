from angee.base.fields import CurrentUserField
from angee.base.models.stamped import StampedModel


class UserStampedMixin(StampedModel):
    """Record who created and last updated a row. Empty means that no user did."""

    created_by = CurrentUserField()
    updated_by = CurrentUserField(auto_now=True)

    class Meta:
        abstract = True
