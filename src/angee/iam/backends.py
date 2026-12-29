from asgiref.sync import sync_to_async
from django.apps import apps
from django.contrib.auth.backends import ModelBackend

from angee.base import current_user
from angee.iam.access import EVERY, access_of


class PermissionBackend(ModelBackend):
    """Answers `user.has_perm("notes.change_note", note)`. Without a record: whether they may do it to every one."""

    def has_perm(self, user, perm, obj=None):
        access = access_of(user)
        app, _, codename = perm.partition(".")
        permission, _, model_name = codename.rpartition("_")
        try:
            model = apps.get_model(app, model_name)
        except LookupError:  # A permission with a name of its own, such as "notes.import".
            return obj is None and perm in access.permissions
        if not isinstance(obj, model | None):
            return False
        if access.condition(model, permission) == EVERY:
            return True
        return obj is not None and access.records(model, permission).filter(pk=obj.pk).exists()

    async def ahas_perm(self, *args, **kwargs):
        return await sync_to_async(self.has_perm)(*args, **kwargs)

    def get_all_permissions(self, user, obj=None):
        """Return those for whole models, also from their roles. `has_module_perms` uses them too."""
        if obj is not None or user.is_superuser:
            return super().get_all_permissions(user, obj)
        return access_of(user).permissions

    async def aget_all_permissions(self, *args, **kwargs):
        return await sync_to_async(self.get_all_permissions)(*args, **kwargs)

    # This finds out who the current user is, so there is none yet.
    def get_user(self, user_id):
        with current_user.override(None):
            return super().get_user(user_id)

    async def aget_user(self, user_id):
        with current_user.override(None):
            return await super().aget_user(user_id)
