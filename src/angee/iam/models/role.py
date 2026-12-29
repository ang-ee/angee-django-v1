from django.conf import settings
from django.db import models

from angee.base.models import BaseModel


class Role(BaseModel):
    """What its holders may do with every record of a model. The role `admin` may do everything."""

    name = models.SlugField(unique=True)
    permissions = models.ManyToManyField("auth.Permission", blank=True, related_name="roles")
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="roles")
    groups = models.ManyToManyField("auth.Group", blank=True, related_name="roles")

    def __str__(self) -> str:
        return self.name
