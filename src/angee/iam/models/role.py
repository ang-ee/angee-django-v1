from django.db import models

from angee.base.models import BaseModel, BaseQuerySet, UnscopedManager
from angee.iam.policy import Policy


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
