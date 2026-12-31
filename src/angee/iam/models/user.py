from collections import defaultdict
from typing import Any, NoReturn

from asgiref.sync import sync_to_async
from django.apps import apps
from django.contrib.auth import models as auth
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.contrib.auth.signals import user_logged_in
from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Q

from angee.base.current_user import sudo
from angee.base.models import BaseModel, BaseQuerySet
from angee.iam.access import NO_ACCESS, Ids, UserAccess, access_of
from angee.iam.models.grant import Grant, GrantQuerySet
from angee.iam.models.role import Role
from angee.iam.models.rule import ZedDefinition
from angee.iam.policy import ADMIN

BaseUserManager = DjangoUserManager.from_queryset(BaseQuerySet)


class UserManager(BaseUserManager["User"]):
    use_in_migrations = False  # A migration has no current user.

    # Signing in asks for a user before anyone is the current user.
    get_by_natural_key = sudo(auth.UserManager.get_by_natural_key)
    aget_by_natural_key = sudo(auth.UserManager.aget_by_natural_key)

    def with_perm(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError("Rules and roles give permissions too, which no single query can answer.")

    # Django passes `is_superuser`, which is no column here.
    def _create_user_object(self, *args: Any, is_superuser: bool = False, **kwargs: Any) -> User:
        user: User = super()._create_user_object(*args, **kwargs)  # type: ignore[misc]
        return user

    @sudo
    @transaction.atomic
    def create_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra_fields: Any
    ) -> User:
        """Create an admin of the system. `manage.py createsuperuser` makes the first admin with it."""
        user = super().create_superuser(username, email, password, **extra_fields)
        role, _ = Role.objects.get_or_create(name=ADMIN)
        Grant.objects.create(role=role, user=user)
        return user

    async def acreate_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra_fields: Any
    ) -> User:
        return await sync_to_async(self.create_superuser)(username, email, password, **extra_fields)


class User(BaseModel, auth.AbstractUser):
    # Django's own fields, but they lead to our proxies, so that the rules count for them too.
    groups = models.ManyToManyField("iam.Group", blank=True, related_name="user_set", related_query_name="user")
    user_permissions = models.ManyToManyField(
        "iam.Permission", blank=True, related_name="user_set", related_query_name="user"
    )

    objects = UserManager()  # type: ignore[assignment]

    # Signing in may store the password again, with a newer hash. Nobody is signed in then.
    check_password = sudo(auth.AbstractUser.check_password)
    acheck_password = sudo(auth.AbstractUser.acheck_password)

    @property
    def is_superuser(self) -> bool:  # type: ignore[override]
        """Whether they are an admin of the system. This takes the place of Django's column."""
        return access_of(self).is_admin

    def get_all_grants(self) -> GrantQuerySet:
        """Return what was granted to them, and to the groups they are in."""
        grants: GrantQuerySet = Grant.objects.filter(Q(user=self) | Q(group__in=self.groups.all()))
        return grants

    @sudo
    def read_access(self) -> UserAccess:
        """Read all that decides what they may do, so that a question about a whole model needs no query."""
        # The request's user may have been disabled or deleted since it was loaded.
        active = type(self)._base_manager.filter(pk=self.pk, is_active=True)
        memberships = active.values_list("groups__name", "groups__pk")
        if not memberships:
            return NO_ACCESS
        groups = {name: pk for name, pk in memberships if pk is not None}
        given = Q(pk__in=self.user_permissions.values("pk")) | Q(group__in=groups.values())
        permissions = (
            auth.Permission.objects.filter(given).order_by().values_list("content_type__app_label", "codename")
        )
        # Not `objects`: if there are many, they become a part of later queries, outside this `sudo`.
        grants = Grant.unscoped.filter(Q(user=self) | Q(group__in=groups.values()))
        ContentType.objects.get_for_models(*apps.get_models())  # Django remembers them.
        policy = ZedDefinition.unscoped.policy()
        roles: dict[tuple[int | None, str], list[Ids]] = defaultdict(list)
        for (kind, role), records in grants.by_role().items():
            for name in policy.with_implied(role):
                roles[kind, name] += records
        return UserAccess(
            policy=policy,
            users=[self.pk],
            groups=set(groups),
            permissions={f"{app}.{codename}" for app, codename in permissions},
            roles=dict(roles),
        )

    # Django's own would ask `is_superuser` in async code, and that may need the database.
    async def ahas_perm(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_perm)(*args, **kwargs)

    async def ahas_module_perms(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_module_perms)(*args, **kwargs)


# When somebody signs in, nobody is signed in yet. Django connects its own function later, under the same name, and
# because this one is there already, that does nothing.
update_last_login = sudo(auth.update_last_login)
user_logged_in.connect(update_last_login, dispatch_uid="update_last_login")
