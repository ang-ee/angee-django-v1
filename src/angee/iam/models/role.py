from collections import defaultdict
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from angee.base.models import BaseModel, BaseQuerySet, UnscopedManager
from angee.iam.policy import Policy, reach


class RoleQuerySet(BaseQuerySet["Role"]):
    def make_for(self, policy: Policy) -> None:
        """Make the roles that these rules have. One that a rule no longer has is deleted, unless somebody has it."""
        wanted = {role for definition in policy.definitions.values() for role in definition.roles}
        have = {role.name: role for role in self.filter(name__contains="#")}
        self.bulk_create([Role(name=name) for name in sorted(wanted - set(have))])
        gone = [
            role.pk
            for name, role in have.items()
            if name not in wanted and name.partition("#")[0] in policy.definitions
        ]
        self.filter(pk__in=gone, given=None).delete()

    def implied(self) -> dict[str, set[str]]:
        """Return the names of the roles that each role implies directly."""
        implied: dict[str, set[str]] = defaultdict(set)
        for role, other in Role.implies.through._base_manager.values_list("from_role__name", "to_role__name"):
            implied[role].add(other)
        return implied


class Role(BaseModel):
    """What someone may do, such as `notes/note#viewer`. The model's rule says what.

    An admin can let a role imply others, and make new ones for that. Whoever has the role then has those too, on the
    same record or on the whole system.
    """

    name = models.CharField(max_length=200, unique=True)
    implies = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="implied_by")

    objects = RoleQuerySet.as_manager()  # type: ignore[assignment]
    unscoped = UnscopedManager.from_queryset(RoleQuerySet)()

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


@receiver(m2m_changed)
def refuse_loops(
    sender: type[models.Model], instance: Any, action: str, reverse: bool, pk_set: set[int], **kwargs: Any
) -> None:
    """Refuse a role that would imply itself."""
    if action != "pre_add" or sender is not Role.implies.through:
        return
    links: dict[int, set[int]] = defaultdict(set)
    for role, other in sender._base_manager.values_list("from_role", "to_role"):
        links[role].add(other)
    implying, implied = (pk_set, {instance.pk}) if reverse else ({instance.pk}, pk_set)
    if implying & reach(implied, links):
        raise ValidationError(f"{instance} would imply itself.")
