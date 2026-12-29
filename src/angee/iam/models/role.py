from django.conf import settings
from django.db import models
from django.db.models import Q

from angee.base.models import BaseModel


class Role(BaseModel):
    """What its holders may do with every record of a model. The role `admin` may do everything."""

    name = models.SlugField(unique=True)
    permissions = models.ManyToManyField("auth.Permission", blank=True, related_name="roles")
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="roles")
    groups = models.ManyToManyField("auth.Group", blank=True, related_name="roles")

    def __str__(self):
        return self.name

    @classmethod
    def held_by(cls, users):
        """Return the roles that these users hold, directly or through a group."""
        # A subquery for each, because joining both would pair every user of a role with every member of its groups.
        roles = cls.unfiltered
        return roles.filter(Q(pk__in=roles.filter(users__in=users)) | Q(pk__in=roles.filter(groups__user__in=users)))
