from django.conf import settings
from django.db import models

from angee.base.current_user import get_current_user
from angee.base.models.stamped import StampedModel, stamped


def user_field():
    return models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+")


class UserStampedMixin(StampedModel):
    """Record who created and last updated a row. Empty means the system did."""

    class Meta:
        abstract = True

    @stamped(user_field(), create_only=True)
    def created_by(self):
        return get_current_user()

    @stamped(user_field())
    def updated_by(self):
        return get_current_user()
