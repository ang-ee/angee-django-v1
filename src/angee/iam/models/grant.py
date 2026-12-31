from collections import defaultdict
from collections.abc import Collection, Sequence
from contextvars import ContextVar
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DEFAULT_DB_ALIAS, models
from django.db.models import Count, Q

from angee.base.models import BaseModel, BaseQuerySet, UnscopedManager
from angee.iam.access import EVERY, NO_RULE, Ids
from angee.iam.models.rule import ZedDefinition
from angee.iam.policy import SYSTEM, model_of
from angee.iam.writes import WriteAuthorizer

MANY = 100  # Beyond this for one role on one model, keep the ids in the database instead of repeating them.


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
        if len(rows) <= MANY:
            ids: dict[tuple[int | None, str], set[Any]] = defaultdict(set)
            for kind, role, pk in rows:
                ids[kind, role].add(pk)
            return {place: [records] for place, records in ids.items()}

        result: dict[tuple[int | None, str], list[Ids]] = {}
        few = Q()
        counts = grants.values_list("content_type", "role__name", "role_id").annotate(Count("pk"))
        for kind, role, role_id, count in counts:
            if kind is not None and count > MANY:
                result[kind, role] = [grants.filter(content_type=kind, role_id=role_id).values("object_id")]
            else:
                few |= Q(content_type=kind, role_id=role_id)
        if few:
            ids = defaultdict(set)
            for kind, role, pk in grants.filter(few).values_list("content_type", "role__name", "object_id"):
                ids[kind, role].add(pk)
            result |= {place: [records] for place, records in ids.items()}
        return result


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
        """Refuse a role on a record when it doesn't belong to that concrete model."""
        super().clean()
        if self.content_type:
            # Every rule role implied by this role must belong to this record's concrete model.
            roles = ZedDefinition.unscoped.db_manager(self._state.db).policy().with_implied(self.role.name)
            prefixes = {name.partition("#")[0] for name in roles if "#" in name}
            target = self.content_type.model_class()
            if (
                not target
                or target._meta.proxy
                or not prefixes
                or SYSTEM in prefixes
                or any(model_of(prefix) is not target for prefix in prefixes)
            ):
                raise ValidationError({"role": "This role is for records of another model."})

    @classmethod
    def check_write(cls, authorizer: WriteAuthorizer, ids: Collection[Any], action: str) -> None:
        """Enforce non-escalation on delegation (`add` / `change`), batched by model.

        Revocation (`delete`) is governed separately by `iam/grant`'s `delete` permission (`record->share`).
        """
        if not ids or action == "delete":
            return
        rows = cls._base_manager.using(authorizer.using).filter(pk__in=ids).order_by()
        grants = list(rows.values_list("role__name", "content_type_id", "object_id"))
        needed_by_model: dict[type[models.Model], dict[Any, set[str]]] = defaultdict(lambda: defaultdict(set))
        for role_name, content_type_id, object_id in grants:
            rule_roles = {name for name in authorizer.access.policy.with_implied(role_name) if "#" in name}
            if content_type_id is None:
                cls._check_system_delegation(authorizer, rule_roles)
                continue
            target = ContentType.objects.db_manager(authorizer.using).get_for_id(content_type_id).model_class()
            if not target or target._meta.proxy:
                raise PermissionDenied("You may not grant a role on this record.")
            if not rule_roles:
                raise PermissionDenied("This role is not for records of this model.")
            definition = authorizer.access.policy.by_model.get(target, NO_RULE)
            for role in rule_roles:
                prefix, _, _ = role.partition("#")
                if prefix == SYSTEM or model_of(prefix) is not target:
                    raise PermissionDenied("This role is not for records of this model.")
                if not authorizer.access.holds_role(target, object_id, role):
                    needed_by_model[target][object_id] |= definition.given_by_roles({role})

        for target, by_id in needed_by_model.items():
            permissions = set().union(*by_id.values())
            if not permissions:
                continue
            questions = {perm: authorizer.access.condition(target, perm) for perm in permissions}
            found = WriteAuthorizer(authorizer.access, target, authorizer.using).read(list(by_id), **questions)
            if not all(found.get(pk, {}).get(perm) for pk, needed in by_id.items() for perm in needed):
                raise PermissionDenied("You may only grant roles whose permissions you already hold.")

    @classmethod
    def _check_system_delegation(cls, authorizer: WriteAuthorizer, rule_roles: set[str]) -> None:
        if not rule_roles:
            raise PermissionDenied("You may only grant roles whose permissions you already hold.")
        for role in rule_roles:
            if (None, role) in authorizer.access.roles:
                continue
            prefix, _, _ = role.partition("#")
            target = None if prefix == SYSTEM else model_of(prefix)
            definition = authorizer.access.policy.by_model.get(target) if target else None
            needed = definition.given_by_roles({role}) if definition else set()
            if not target or not needed or any(authorizer.access.condition(target, perm) != EVERY for perm in needed):
                raise PermissionDenied("You may only grant roles whose permissions you already hold.")
