from typing import Any

from asgiref.sync import sync_to_async
from django.apps import apps
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import AnonymousUser
from django.db.models import Model

from angee.base import current_user
from angee.iam.access import EVERY, access_of
from angee.iam.models import User


class PermissionBackend(ModelBackend):
    """Answers `user.has_perm("notes.change_note", note)`. Without a record: whether they may do it to every one."""

    def has_perm(self, user: User | AnonymousUser, perm: str, obj: Model | None = None) -> bool:
        access = access_of(user)
        app, _, codename = perm.partition(".")
        permission, _, model_name = codename.rpartition("_")
        try:
            model = apps.get_model(app, model_name)
        except LookupError:  # A permission with a name of its own, such as "notes.import".
            return obj is None and perm in access.permissions
        if not isinstance(obj, (model._meta.concrete_model or model) | None):  # A proxy has the rules of its original.
            return False
        if access.condition(model, permission) == EVERY:
            return True
        return obj is not None and access.records(model, permission).filter(pk=obj.pk).exists()

    async def ahas_perm(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_perm)(*args, **kwargs)

    def get_all_permissions(self, user: User | AnonymousUser, obj: Model | None = None) -> set[str]:
        """Include whole-model permissions given by the rules."""
        if obj is not None:
            return set()
        access = access_of(user)
        django = super().get_all_permissions(user) if access.is_admin else access.permissions  # type: ignore[arg-type]
        return django.union(access.rule_permissions())

    async def aget_all_permissions(self, *args: Any, **kwargs: Any) -> set[str]:
        return await sync_to_async(self.get_all_permissions)(*args, **kwargs)

    def has_module_perms(self, user: User | AnonymousUser, app_label: str) -> bool:
        """Check the requested app without evaluating rules for every installed app."""
        access = access_of(user)
        if access.is_admin or any(name.startswith(f"{app_label}.") for name in access.permissions):
            return True
        return any(access.rule_permissions(app_label))

    async def ahas_module_perms(self, *args: Any, **kwargs: Any) -> bool:
        return await sync_to_async(self.has_module_perms)(*args, **kwargs)

    # Which permissions somebody has doesn't depend on who may view permissions and groups.
    get_user_permissions = current_user.sudo(ModelBackend.get_user_permissions)
    get_group_permissions = current_user.sudo(ModelBackend.get_group_permissions)
    aget_user_permissions = current_user.sudo(ModelBackend.aget_user_permissions)
    aget_group_permissions = current_user.sudo(ModelBackend.aget_group_permissions)

    # This finds out who the current user is, so there is none yet.
    def get_user(self, user_id: int) -> User | None:  # type: ignore[override]
        with current_user.sudo():
            return super().get_user(user_id)

    async def aget_user(self, user_id: int) -> User | None:  # type: ignore[override]
        with current_user.sudo():
            return await super().aget_user(user_id)
