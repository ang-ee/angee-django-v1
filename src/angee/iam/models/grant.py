from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, models
from django.db.models import Count, Q

from angee.base.models import BaseModel, BaseQuerySet, UnscopedManager
from angee.iam.access import Ids
from angee.iam.models.role import Role
from angee.iam.policy import model_of, reach

MANY = 1000  # With more grants of one role than this, the ids of their records stay in the database.


class GrantsField(GenericRelation):
    """The grants on a record, which Django deletes together with it."""

    def bulk_related_objects(self, objs: Sequence[models.Model], using: str = DEFAULT_DB_ALIAS) -> models.QuerySet[Any]:
        # A record of a child model may also have been shared as a record of its parent.
        types = ContentType.objects.get_for_models(self.model, *self.model._meta.all_parents).values()
        ids = [obj.pk for obj in objs]
        return self.related_model._base_manager.using(using).filter(content_type__in=types, object_id__in=ids)


class GrantQuerySet(BaseQuerySet["Grant"]):
    def by_role(self) -> dict[tuple[int | None, str], list[Ids]]:
        """Return which roles these grants give, and on which records, as {(content type, role): ids}.

        Without a content type, the role is on the whole system.
        """
        ids: dict[tuple[int | None, str], Ids] = {}
        few = Q()
        for type, role, count in self.order_by().values_list("content_type", "role__name").annotate(Count("pk")):
            if type and count > MANY:
                ids[type, role] = self.filter(content_type=type, role__name=role).values("object_id")
            else:
                few |= Q(content_type=type, role__name=role)
        if few:
            found = defaultdict(set)
            for type, role, id in self.filter(few).values_list("content_type", "role__name", "object_id"):
                found[type, role].add(id)
            ids |= found
        return {place: [records] for place, records in ids.items()}


class Grant(BaseModel):
    """A user or a group has a role, on one record or on the whole system."""

    role = models.ForeignKey("iam.Role", models.CASCADE, related_name="given")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, null=True, blank=True, related_name="+")
    group = models.ForeignKey("iam.Group", models.CASCADE, null=True, blank=True, related_name="+")
    content_type = models.ForeignKey(
        "contenttypes.ContentType", models.CASCADE, null=True, blank=True, related_name="+"
    )
    object_id = models.PositiveBigIntegerField(null=True, blank=True)
    record = GenericForeignKey()

    objects = GrantQuerySet.as_manager()  # type: ignore[assignment]
    unscoped = UnscopedManager.from_queryset(GrantQuerySet)()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(user=None) ^ Q(group=None), name="grant_to_user_or_group"),
            models.CheckConstraint(
                condition=Q(content_type=None, object_id=None) | Q(content_type__isnull=False, object_id__isnull=False),
                name="grant_on_record_or_everywhere",
            ),
            models.UniqueConstraint(fields=["user", "role", "content_type", "object_id"], name="unique_user_grant"),
            models.UniqueConstraint(fields=["group", "role", "content_type", "object_id"], name="unique_group_grant"),
            # A database takes two empty values for different ones, so grants without a record need their own.
            models.UniqueConstraint(fields=["user", "role"], condition=Q(object_id=None), name="unique_user_role"),
            models.UniqueConstraint(fields=["group", "role"], condition=Q(object_id=None), name="unique_group_role"),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"], name="grants_of_a_record")]

    def __str__(self) -> str:
        return f"{self.user or self.group}: {self.role}"

    def clean(self) -> None:
        """Refuse a role on a record of another model, where it would do nothing."""
        super().clean()
        # A role that an admin made is for the records of the roles it implies.
        roles = [self.role.name] if "#" in self.role.name else reach([self.role.name], Role.unscoped.implied())
        models = {model_of(name.partition("#")[0]) for name in roles if "#" in name}
        if self.content_type and self.content_type.model_class() not in models:
            raise ValidationError({"role": "This role is for records of another model."})
