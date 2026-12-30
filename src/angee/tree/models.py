from collections.abc import Iterable
from typing import Any, ClassVar, cast

from django.core import checks
from django.core.exceptions import FieldError, ValidationError
from django.db import models, router, transaction
from django.db.models import CASCADE, PROTECT, RESTRICT, Count
from django.db.models.base import ModelBase

from angee.base.models import BaseQuerySet, UnscopedManager
from angee.tree.ancestors import (
    add_ancestors,
    lock_descendants,
    lock_parents,
    rebuild_ancestors,
    remove_ancestors,
    tree_model,
)


class TreeQuerySet[M: TreeMixin](BaseQuerySet[M]):
    """Keep `ancestors` right when many records are written at once."""

    def update(self, **values: Any) -> int:
        if any(self.model._meta.get_field(name).name == "parent" for name in values):
            raise FieldError("To move a record, change its parent and call save().")
        return super().update(**values)

    @transaction.atomic
    def bulk_create(self, objs: Iterable[M], *args: Any, **kwargs: Any) -> list[M]:
        """Create records whose parents exist already. So create a whole tree one level at a time, from the top."""
        objs = list(objs)
        self._for_write = True  # As in Django: `self.db` is then the database that is written to.
        to_python = tree_model(self.model)._meta.pk.to_python
        above = lock_parents(self.model, {to_python(obj.parent_id) for obj in objs}, self.db)
        objs = super().bulk_create(objs, *args, **kwargs)
        add_ancestors(self.model, {obj.pk: above[to_python(obj.parent_id)] for obj in objs}, self.db)
        return objs


class TreeManager[M: TreeMixin](UnscopedManager.from_queryset(TreeQuerySet)[M]):
    """Every record of a tree, whoever the current user is."""

    def rebuild_ancestors(self) -> None:
        """Work out all `ancestors` again from `parent`, for example when a model with records becomes a tree."""
        rebuild_ancestors(self.model, self._db)


class TreeMixin(models.Model):
    """A record that can lie in another one of its model, its `parent`.

    `ancestors` are all records above it, and `descendants` all below it, both without the record itself. They are
    stored, so that a query needs no recursion. Only `angee.tree` writes them, and it sees every record, also those that
    the current user may not view.
    """

    parent = models.ForeignKey("self", RESTRICT, null=True, blank=True, related_name="children")
    ancestors: ClassVar[Any] = models.ManyToManyField(
        "self", symmetrical=False, related_name="descendants", editable=False
    )

    objects = TreeQuerySet.as_manager()
    unscoped = TreeManager()

    class Meta:
        abstract = True

    def get_ancestors(self) -> models.QuerySet:
        """Return the records above this one, from the top down."""
        # Each has one more above it than the one before.
        return cast(models.QuerySet, self.ancestors.alias(level=Count("ancestors")).order_by("level"))

    def save_base(
        self,
        raw: bool = False,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using):
            writes_parent = update_fields is None or {"parent", "parent_id"} & set(update_fields)
            move = self._lock_move(using) if writes_parent and not raw else None
            super().save_base(raw, force_insert, force_update, using, update_fields)
            if move:
                below, above = move
                model, moved = tree_model(type(self)), {self.pk, *below}
                old = set(model._base_manager.using(using).filter(descendants=self.pk).values_list("pk", flat=True))
                remove_ancestors(model, moved, old - above, using)
                add_ancestors(model, dict.fromkeys(moved, above - old), using)

    def _lock_move(self, using: str) -> tuple[set[Any], set[Any]] | None:
        """Return the records below this one and those that will be above it, or None if its parent stays the same."""
        model = tree_model(type(self))
        parent = model._meta.pk.to_python(self.parent_id)
        # Compared with the stored parent, because someone else may have moved the record since it was read.
        stored = model._base_manager.using(using).select_for_update(no_key=True).filter(pk=self.pk)
        if parent == stored.values_list("parent_id", flat=True).first():
            return None
        below = lock_descendants(model, self.pk, using) if self.pk else set()
        above = lock_parents(model, {parent}, using)[parent]
        if self.pk in above:
            raise ValidationError({"parent": "A record can't lie in itself, or in one below it."})
        return below, above

    @classmethod
    def check(cls, **kwargs: Any) -> list[checks.CheckMessage]:
        errors = super().check(**kwargs)
        for manager in {*cls._meta.managers, cls._base_manager}:
            if not isinstance(manager.get_queryset(), TreeQuerySet):
                hint = "Extend TreeQuerySet, and list TreeMixin before BaseModel."
                errors.append(
                    checks.Error(f"{manager} does not use TreeQuerySet.", hint=hint, obj=cls, id="angee.E004")
                )
        if cls._meta.get_field("parent").remote_field.on_delete not in (CASCADE, PROTECT, RESTRICT):
            hint = "Use RESTRICT, PROTECT or CASCADE. Django would otherwise change `parent` without `ancestors`."
            errors.append(
                checks.Error(
                    "`parent` has another on_delete than a tree can have.", hint=hint, obj=cls, id="angee.E005"
                )
            )
        return errors
