from asgiref.sync import sync_to_async
from django.apps import apps
from django.contrib.auth import models as auth
from django.db import transaction

from angee.base.models import BaseModel
from angee.base.querysets import BaseQuerySet


class UserManager(auth.UserManager.from_queryset(BaseQuerySet)):
    use_in_migrations = False  # A migration has no current user.

    # Signing in asks for a user before anyone is the current user.
    def get_by_natural_key(self, username):
        return self.model.unfiltered.get(username=username)

    async def aget_by_natural_key(self, username):
        return await self.model.unfiltered.aget(username=username)

    # Django passes `is_superuser`, which is no column here.
    def _create_user_object(self, *args, is_superuser=False, **kwargs):
        return super()._create_user_object(*args, **kwargs)

    @transaction.atomic
    def create_superuser(self, *args, **kwargs):
        """Create a user with the admin role. `manage.py createsuperuser` makes the first admin with it."""
        user = super().create_superuser(*args, **kwargs)
        role, _ = apps.get_model("iam.Role").unfiltered.get_or_create(name="admin")
        role.users.add(user)
        return user

    async def acreate_superuser(self, *args, **kwargs):
        return await sync_to_async(self.create_superuser)(*args, **kwargs)


class User(BaseModel, auth.AbstractUser):
    objects = UserManager()

    @property
    def is_superuser(self):
        """Whether they hold the admin role. This takes the place of Django's column."""
        from angee.iam.access import access_of  # It imports the models.

        return "admin" in access_of(self).roles

    # Django's own would ask `is_superuser` in async code, and that may need the database.
    async def ahas_perm(self, *args, **kwargs):
        return await sync_to_async(self.has_perm)(*args, **kwargs)

    async def ahas_module_perms(self, *args, **kwargs):
        return await sync_to_async(self.has_module_perms)(*args, **kwargs)
