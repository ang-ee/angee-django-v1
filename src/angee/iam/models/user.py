from typing import Any, NoReturn

from asgiref.sync import sync_to_async
from django.apps import apps
from django.contrib.auth import models as auth
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q, QuerySet

from angee.base.current_user import sudo
from angee.base.models import BaseModel, BaseQuerySet
from angee.iam import zed
from angee.iam.access import Access, access_of
from angee.iam.models.grant import Grant
from angee.iam.models.role import Role
from angee.iam.models.rule import Rule

BaseUserManager = DjangoUserManager.from_queryset(BaseQuerySet)


class UserManager(BaseUserManager["User"]):
    use_in_migrations = False  # A migration has no current user.

    # Signing in asks for a user before anyone is the current user.
    get_by_natural_key = sudo(auth.UserManager.get_by_natural_key)
    aget_by_natural_key = sudo(auth.UserManager.aget_by_natural_key)

    def with_perm(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError("Rules, roles and grants give permissions too, which no single query can answer.")

    # Django passes `is_superuser`, which is no column here.
    def _create_user_object(self, *args: Any, is_superuser: bool = False, **kwargs: Any) -> User:
        user: User = super()._create_user_object(*args, **kwargs)  # type: ignore[misc]
        return user

    @sudo
    @transaction.atomic
    def create_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra_fields: Any
    ) -> User:
        """Create a user with the admin role. `manage.py createsuperuser` makes the first admin with it."""
        user = super().create_superuser(username, email, password, **extra_fields)
        role, _ = Role.objects.get_or_create(name="admin")
        role.users.add(user)
        return user

    async def acreate_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra_fields: Any
    ) -> User:
        return await sync_to_async(self.create_superuser)(username, email, password, **extra_fields)


class User(BaseModel, auth.AbstractUser):
    objects = UserManager()  # type: ignore[assignment]

    @property
    def is_superuser(self) -> bool:  # type: ignore[override]
        """Whether they hold the admin role. This takes the place of Django's column."""
        return "admin" in access_of(self).roles

    def get_all_roles(self) -> QuerySet[Role]:
        """Return their roles, also those of their groups. `roles` has only their own."""
        # A subquery for each, because joining both would pair every user of a role with every one of its groups.
        by_group = Role.objects.filter(groups__in=self.groups.all())
        return Role.objects.filter(Q(pk__in=self.roles.all()) | Q(pk__in=by_group))

    @sudo
    def read_access(self) -> Access:
        """Read all that decides what they may do, so that a question about a whole model needs no query."""
        groups = dict(self.groups.values_list("name", "pk"))
        roles = dict(self.get_all_roles().values_list("name", "pk"))
        own = Q(pk__in=self.user_permissions.all())
        held = own | Q(group__in=groups.values()) | Q(roles__in=roles.values())
        permissions = auth.Permission.objects.filter(held).values_list("content_type__app_label", "codename")
        # Not `objects`: if there are many, they become a part of later queries, outside this `sudo`.
        grants = Grant.unfiltered.filter(Q(user=self) | Q(group__in=groups.values()))
        ContentType.objects.get_for_models(*apps.get_models())  # Django remembers them.
        return Access(
            policy={
                model: definition
                for type, definition in Rule.unfiltered.policy().items()
                if (model := zed.model_of(type))
            },
            users=[self.pk],
            groups=groups,
            roles=roles,
            permissions={f"{app}.{codename}" for app, codename in permissions},
            granted=grants.record_ids(),
        )

    # Django's own would ask `is_superuser` in async code, and that may need the database.
    async def ahas_perm(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_perm)(*args, **kwargs)

    async def ahas_module_perms(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_module_perms)(*args, **kwargs)
