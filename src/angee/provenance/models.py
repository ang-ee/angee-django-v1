from django.db import models

from angee.base.models import BaseModel


class IdempotencyKey(BaseModel):
    """A mutation that `created_by` sent with `@idempotent`, and the record it answered with."""

    key = models.UUIDField()
    request = models.CharField(max_length=64, help_text="A hash of the mutation's name and values.")
    record = models.CharField(max_length=255, help_text="The primary key. Empty when the answer was `null`.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["created_by", "key"], name="unique_idempotency_key")]
        indexes = [models.Index(fields=["created_at"])]
