from collections import defaultdict
from collections.abc import Collection, Sequence
from typing import Any

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import DEFAULT_DB_ALIAS, models
from django.db.models import Count, Q

from angee.base.models import BaseModel, BaseQuerySet, UnfilteredManager

MANY = 1000  # With more grants of one relation than this, their ids stay in the database.


class GrantsField(GenericRelation):
    """The grants on a record, which Django deletes together with it."""

    def bulk_related_objects(self, objs: Sequence[models.Model], using: str = DEFAULT_DB_ALIAS) -> models.QuerySet:
        # A record of a child model may also have been shared as a record of its parent.
        types = ContentType.objects.get_for_models(self.model, *self.model._meta.all_parents).values()
        ids = [obj.pk for obj in objs]
        return self.related_model._base_manager.using(using).filter(content_type__in=types, object_id__in=ids)


class GrantQuerySet(BaseQuerySet):
    def record_ids(self) -> dict[tuple[int, str], Collection[int] | models.QuerySet]:
        """Return the ids of the granted records, as {(content type, relation): ids}."""
        ids: Any = defaultdict(set)
        few = Q()
        for type, relation, count in self.values_list("content_type", "relation").annotate(Count("pk")):
            kind = Q(content_type=type, relation=relation)
            if count > MANY:
                ids[type, relation] = self.filter(kind).values("object_id")
            else:
                few |= kind
        if few:
            for type, relation, id in self.filter(few).values_list("content_type", "relation", "object_id"):
                ids[type, relation].add(id)
        return dict(ids)


class Grant(BaseModel):
    """A user or a group holds a relation, such as `viewer`, on one record."""

    content_type = models.ForeignKey("contenttypes.ContentType", models.CASCADE, related_name="+")
    object_id = models.PositiveBigIntegerField()
    record = GenericForeignKey()
    relation = models.SlugField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, null=True, blank=True, related_name="+")
    group = models.ForeignKey("auth.Group", models.CASCADE, null=True, blank=True, related_name="+")

    objects = GrantQuerySet.as_manager()  # type: ignore[assignment]
    unfiltered = UnfilteredManager.from_queryset(GrantQuerySet)()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(user=None) ^ Q(group=None), name="grant_to_user_or_group"),
            models.UniqueConstraint(fields=["user", "content_type", "relation", "object_id"], name="unique_user_grant"),
            models.UniqueConstraint(
                fields=["group", "content_type", "relation", "object_id"], name="unique_group_grant"
            ),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"], name="grants_of_a_record")]

    def __str__(self) -> str:
        return f"{self.user or self.group}: {self.relation}"
