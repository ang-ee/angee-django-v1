"""Django's own groups and permissions, protected by rules. The tables are Django's."""

from django.contrib.auth import models as auth
from django.db import models

from angee.base.fields import SqidField
from angee.base.models.base import BaseModelMetaclass, WriteQuerySet
from angee.iam.models.protected import CheckedModel
from angee.iam.query import PermissionQuery


class NativeManager[M: CheckedModel](models.Manager.from_queryset(WriteQuerySet)[M]):  # type: ignore[misc]
    """What the current user may view of a model that Django itself declares."""

    def get_queryset(self) -> WriteQuerySet[M]:
        return WriteQuerySet(self.model, PermissionQuery(self.model), self._db, self._hints)  # type: ignore[attr-defined]


class GroupManager(auth.GroupManager.from_queryset(WriteQuerySet)):  # type: ignore[misc]
    use_in_migrations = False


class PermissionManager(auth.PermissionManager.from_queryset(WriteQuerySet)):  # type: ignore[misc]
    use_in_migrations = False


class Group(CheckedModel, auth.Group, metaclass=BaseModelMetaclass):
    """Users who belong together. Give a role to the group, and all of them have it."""

    sqid = SqidField()

    objects = NativeManager()
    unscoped = GroupManager()

    class Meta:
        proxy = True
        default_permissions = ()


class Permission(CheckedModel, auth.Permission, metaclass=BaseModelMetaclass):
    """One of Django's permissions, such as `notes.view_note`. It counts for every record, whatever the rule says."""

    sqid = SqidField()

    objects = NativeManager()
    unscoped = PermissionManager()

    class Meta:
        proxy = True
        default_permissions = ()
