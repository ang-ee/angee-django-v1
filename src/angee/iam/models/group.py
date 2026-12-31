"""Django's own groups and permissions, protected by rules. The tables are Django's."""

from django.contrib.auth import models as auth

from angee.base.fields import SqidField
from angee.base.models import UnscopedManager
from angee.base.models.base import BaseManager, BaseModelMetaclass
from angee.iam.models.protected import AccessControlMixin


class GroupManager(UnscopedManager, auth.GroupManager):
    use_in_migrations = False


class PermissionManager(UnscopedManager, auth.PermissionManager):
    use_in_migrations = False


class Group(AccessControlMixin, auth.Group, metaclass=BaseModelMetaclass):
    """Users who belong together. Give a role to the group, and all of them have it."""

    sqid = SqidField()

    objects = BaseManager()
    unscoped = GroupManager()

    class Meta:
        proxy = True
        default_permissions = ()


class Permission(AccessControlMixin, auth.Permission, metaclass=BaseModelMetaclass):
    """One of Django's permissions, such as `notes.view_note`. It counts for every record, whatever the rule says."""

    sqid = SqidField()

    objects = BaseManager()
    unscoped = PermissionManager()

    class Meta:
        proxy = True
        default_permissions = ()
