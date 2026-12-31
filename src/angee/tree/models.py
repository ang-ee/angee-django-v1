from collections.abc import Iterable
from typing import Any, ClassVar, cast

from django.core import checks
from django.core.exceptions import FieldError, ValidationError
from django.db import models, router, transaction
from django.db.models import CASCADE, PROTECT, RESTRICT, Count
from django.db.models.base import ModelBase

from angee.base.current_user import sudo
from angee.base.models import BaseQuerySet, UnscopedManager
from angee.tree.management import add_ancestors

# Two changes at once must see each other. So whoever puts a record under a parent locks the parent, and whoever moves
# a record locks all that moves with it. Each reads the ancestors only after that. PostgreSQL's own lock for a foreign
# key would come too late, because Django has it checked at the end of the transaction. SQLite has one writer anyway.


class TreeQuerySet[M: TreeMixin](BaseQuerySet[M]):
    """Keep `ancestors` right when many records are written at once."""

    def update(self, **values: Any) -> int:
        if any(self.model._meta.get_field(name).name == "parent" for name in values):
            raise FieldError("To move a record, change its parent and call save().")
        return super().update(**values)

    def bulk_create(self, objs: Iterable[M], *args: Any, **kwargs: Any) -> list[M]:
        """Create records whose parents exist already. So create a whole tree one level at a time, from the top."""
        return super().bulk_create(objs, *args, **kwargs)

    def _bulk_create(self, objs: list[M], *args: Any, **kwargs: Any) -> list[M]:
        self._for_write = True  # As in Django: `self.db` is then the database that is written to.
        parents = self.model._base_manager.using(self.db).filter(pk__in={obj.parent_id for obj in objs} - {None})
        above = {parent.pk: {parent.pk} for parent in parents.select_for_update(no_key=True).order_by("pk")}
        for parent, ancestor in parents.filter(ancestors__isnull=False).values_list("pk", "ancestors"):
            above[parent].add(ancestor)
        objs = super()._bulk_create(objs, *args, **kwargs)
        to_python = self.model._meta.pk.to_python
        add_ancestors(self.model, {obj.pk: above.get(to_python(obj.parent_id), ()) for obj in objs}, self.db)
        return objs


class TreeMixin(models.Model):
    """A record that can lie in another one of its model, its `parent`.

    `ancestors` are all records above it, and `descendants` all below it, both without the record itself. They are
    stored, so that a query needs no recursion. Only this addon writes them, and it sees every record, also those that
    the current user may not view.
    """

    parent = models.ForeignKey("self", RESTRICT, null=True, blank=True, related_name="children")
    ancestors: ClassVar[Any] = models.ManyToManyField(
        "self", symmetrical=False, related_name="descendants", editable=False
    )

    objects = TreeQuerySet.as_manager()
    unscoped = UnscopedManager.from_queryset(TreeQuerySet)()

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
                self._move(*move, using)

    def _lock_move(self, using: str) -> tuple[set[Any], set[Any]] | None:
        """Return the records below this one and those that will be above it, or None if its parent stays the same."""
        records = self._tree(using)
        locked = records.select_for_update(no_key=True).order_by("pk")
        parent = records.model._meta.pk.to_python(self.parent_id)
        # Compared with the stored parent, because someone else may have moved the record since it was read.
        if parent == locked.filter(pk=self.pk).values_list("parent_id", flat=True).first():
            return None
        below: set[Any] = set()
        if self.pk:
            inside = records.filter(ancestors=self.pk).values("pk")
            # While we waited for a lock, its holder may have added a record.
            while (found := set(locked.filter(pk__in=inside).values_list("pk", flat=True))) != below:
                below = found
        above = set(locked.filter(pk=parent).values_list("pk", flat=True))
        above |= set(records.filter(descendants__in=above).values_list("pk", flat=True))
        if self.pk in above:
            raise ValidationError({"parent": "A record can't lie in itself, or in one below it."})
        return below, above

    @sudo
    def _move(self, below: set[Any], above: set[Any], using: str) -> None:
        """Take this record and those below it out of their old ancestors, and put them under the new ones."""
        records = self._tree(using)
        for ancestor in records.filter(descendants=self.pk).exclude(pk__in=above):
            ancestor.descendants.remove(self.pk, *below)
        for ancestor in records.filter(pk__in=above).exclude(descendants=self.pk):
            ancestor.descendants.add(self.pk, *below)

    def _tree(self, using: str) -> models.QuerySet:
        """Return all records of the tree. For a child model, they are those of the model it inherits from."""
        model = cast("type[models.Model]", self._meta.get_field("parent").model)
        return model._base_manager.using(using)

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
