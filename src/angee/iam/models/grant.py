from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import DEFAULT_DB_ALIAS, models
from django.db.models import Q

from angee.base.models import BaseModel


class GrantsField(GenericRelation):
    """The grants on a record, which Django deletes together with it."""

    def bulk_related_objects(self, objs, using=DEFAULT_DB_ALIAS):
        # A record of a child model may also have been shared as a record of its parent.
        types = ContentType.objects.get_for_models(self.model, *self.model._meta.all_parents).values()
        ids = [obj.pk for obj in objs]
        return self.related_model.unfiltered.using(using).filter(content_type__in=types, object_id__in=ids)


class Grant(BaseModel):
    """A user or a group holds a relation, such as `viewer`, on one record."""

    content_type = models.ForeignKey("contenttypes.ContentType", models.CASCADE, related_name="+")
    object_id = models.PositiveBigIntegerField()
    record = GenericForeignKey()
    relation = models.SlugField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, null=True, blank=True, related_name="+")
    group = models.ForeignKey("auth.Group", models.CASCADE, null=True, blank=True, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(user=None) ^ Q(group=None), name="grant_to_user_or_group"),
            models.UniqueConstraint(fields=["user", "content_type", "relation", "object_id"], name="unique_user_grant"),
            models.UniqueConstraint(
                fields=["group", "content_type", "relation", "object_id"], name="unique_group_grant"
            ),
        ]

    def __str__(self):
        return f"{self.user or self.group}: {self.relation}"
