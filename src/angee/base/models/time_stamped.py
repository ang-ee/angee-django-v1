from django.db import models
from django.utils import timezone

from angee.base.models.stamped import StampedModel


class TimeStampedMixin(StampedModel):
    """Record when a row was created and last updated."""

    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
