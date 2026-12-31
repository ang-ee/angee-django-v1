"""Django's own groups and permissions, protected by rules. The tables are Django's."""

from collections.abc import Iterable
from typing import Any

from django.contrib.auth import models as auth
from django.db import models

from angee.base.fields import SqidField
from angee.base.models.base import BaseModelMetaclass
from angee.iam.models.protected import CheckedModel
from angee.iam.query import PermissionQuery


class NativeQuerySet[M: CheckedModel](models.QuerySet[M]):
    def update(self, **values: Any) -> int:
        with self.model.checked("change", self, set(values)) as rows:
            return super(NativeQuerySet, rows).update(**values)

    def delete(self) -> tuple[int, dict[str, int]]:
        with self.model.checked("delete", self) as rows:
            return super(NativeQuerySet, rows).delete()

    delete.alters_data = True  # type: ignore[attr-defined]
    delete.queryset_only = True  # type: ignore[attr-defined]

    # Without Django's options for conflicts, as in `BaseQuerySet`. It would be unclear which records were written.
    def bulk_create(self, objs: Iterable[M], batch_size: int | None = None) -> list[M]:  # type: ignore[override]
        objs = list(objs)
        with self.model.checked("add", objs):
            return super().bulk_create(objs, batch_size)


class NativeManager[M: CheckedModel](models.Manager.from_queryset(NativeQuerySet)[M]):  # type: ignore[misc]
    """What the current user may view of a model that Django itself declares."""

    def get_queryset(self) -> NativeQuerySet[M]:
        return NativeQuerySet(self.model, PermissionQuery(self.model), self._db, self._hints)  # type: ignore[attr-defined]


class GroupManager(auth.GroupManager.from_queryset(NativeQuerySet)):  # type: ignore[misc]
    use_in_migrations = False


class PermissionManager(auth.PermissionManager.from_queryset(NativeQuerySet)):  # type: ignore[misc]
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
