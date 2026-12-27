from django.db import models
from django.utils import timezone

from angee.base.models.stamped import StampedModel, stamped


class TimeStampedMixin(StampedModel):
    """Record when a row was created and last updated."""

    class Meta:
        abstract = True

    @stamped(models.DateTimeField(), create_only=True)
    def created_at(self):
        return timezone.now()

    @stamped(models.DateTimeField())
    def updated_at(self):
        return timezone.now()
