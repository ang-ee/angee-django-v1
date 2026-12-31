from collections import defaultdict
from collections.abc import Sequence
from contextvars import ContextVar
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, models
from django.db.models import Q

from angee.base.models import BaseModel, BaseQuerySet, UnscopedManager
from angee.iam.access import Ids
from angee.iam.models.rule import ZedDefinition
from angee.iam.policy import model_of

MANY = 100  # Beyond this, keep the ids in the database instead of repeating them in every query.


class GrantsField(GenericRelation):
    """The grants on a record, which Django deletes together with it."""

    # Django's collector doesn't forward delete(keep_parents=True) to generic relations.
    keep_parents_of: ClassVar[ContextVar[models.Model | None]] = ContextVar("keep_parents_of", default=None)

    def bulk_related_objects(self, objs: Sequence[models.Model], using: str = DEFAULT_DB_ALIAS) -> models.QuerySet[Any]:
        grants = super().bulk_related_objects(objs, using)
        # A child may have been shared as its parent, whose primary key can differ.
        if objs and self.model._meta.all_parents and objs[0] is not self.keep_parents_of.get():
            types = ContentType.objects.db_manager(using).get_for_models(*self.model._meta.all_parents)
            for parent, kind in types.items():
                ids = [parent._meta.pk.value_from_object(obj) for obj in objs]
                grants |= self.related_model._base_manager.using(using).filter(content_type=kind, object_id__in=ids)
        return grants


class GrantQuerySet(BaseQuerySet["Grant"]):
    def by_role(self) -> dict[tuple[int | None, str], list[Ids]]:
        """Return which roles these grants give, and on which records, as {(content type, role): ids}.

        Without a content type, the role is on the whole system.
        """
        grants = self.order_by()
        rows = list(grants.values_list("content_type", "role__name", "object_id")[: MANY + 1])
        if len(rows) > MANY:
            roles = grants.values_list("content_type", "role__name", "role_id").distinct()
            return {
                (kind, role): [grants.filter(content_type=kind, role_id=role_id).values("object_id")]
                for kind, role, role_id in roles
            }
        ids = defaultdict(set)
        for kind, role, pk in rows:
            ids[kind, role].add(pk)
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
        if not self.content_type:
            return
        # A role that an admin made is for the records of the roles it implies.
        role = self.role.name
        roles = {role}
        if "#" not in role:
            policy = ZedDefinition.unscoped.db_manager(self._state.db).policy()
            roles = policy.roles_for(role)
        models = {model_of(name.partition("#")[0]) for name in roles if "#" in name}
        if self.content_type.model_class() not in models:
            raise ValidationError({"role": "This role is for records of another model."})
