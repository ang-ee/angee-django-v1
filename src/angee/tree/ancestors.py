"""Writes the `ancestors` of a tree, from the `parent` of each record."""

from collections.abc import Collection, Mapping
from typing import Any, cast

from django.core.exceptions import ValidationError
from django.db import models, router, transaction


def rebuild_ancestors(model: type[models.Model], using: str | None = None) -> None:
    """Work out all `ancestors` again from `parent`.

    `Folder.unscoped.rebuild_ancestors()` calls this. A data migration that wrote `parent` calls it directly, because
    the models in a migration don't have our managers.
    """
    model = tree_model(model)
    using = using or router.db_for_write(model)
    with transaction.atomic(using):
        parents = dict(model._base_manager.using(using).select_for_update().values_list("pk", "parent_id"))
        above: dict[Any, set[Any]] = {}
        for pk, parent in parents.items():
            above[pk] = set()
            while parent is not None:
                if parent in above[pk] or parent == pk:
                    raise ValidationError(f"{model._meta.label} {pk} lies in itself.")
                above[pk].add(parent)
                parent = parents[parent]
        links(model, using).all().delete()
        add_ancestors(model, above, using)


def tree_model(model: type[models.Model]) -> type[models.Model]:
    """Return the model that has the `parent`. For a child model, that is the one it inherits from."""
    return cast("type[models.Model]", model._meta.get_field("parent").model)


def links(model: type[models.Model], using: str) -> models.QuerySet:
    """Return the table behind `ancestors`."""
    through: type[models.Model] = model._meta.get_field("ancestors").remote_field.through
    return through._base_manager.using(using)


def link_fields(model: type[models.Model]) -> tuple[str, str]:
    """Return its two fields: the one for the record below, and the one for the record above."""
    field: Any = model._meta.get_field("ancestors")
    return field.m2m_field_name(), field.m2m_reverse_field_name()


# Two changes at once must see each other. So whoever puts a record under a parent locks the parent, and whoever moves
# a record locks all that moves with it. Each reads the ancestors only after that. PostgreSQL's own lock for a foreign
# key would come too late, because Django has it checked at the end of the transaction. SQLite has one writer anyway.
def lock_parents(model: type[models.Model], pks: Collection[Any], using: str) -> dict[Any, set[Any]]:
    """Return for each parent the ancestors of a record that is put under it, as {parent: pks}."""
    model = tree_model(model)
    pks = set(pks) - {None}
    rows = model._base_manager.using(using)
    parents = rows.select_for_update(no_key=True).filter(pk__in=pks).order_by("pk").values_list("pk", flat=True)
    above = {pk: {pk} for pk in parents}
    if missing := pks - set(above):
        raise ValidationError({"parent": f"There is no {model._meta.verbose_name} {min(missing)} yet to be a parent."})
    below_field, above_field = link_fields(model)
    found = links(model, using).filter(**{f"{below_field}__in": pks})
    for pk, ancestor in found.values_list(below_field, above_field):
        above[pk].add(ancestor)
    return {None: set(), **above}


def lock_descendants(model: type[models.Model], pk: Any, using: str) -> set[Any]:
    """Return the records below this one. Afterwards nobody else can add one until the transaction ends."""
    rows = model._base_manager.using(using)
    below = rows.filter(pk__in=rows.filter(ancestors=pk).values("pk")).order_by("pk").values_list("pk", flat=True)
    locked: set[Any] = set()
    # While we waited for a lock, its holder may have added a record.
    while (found := set(below.select_for_update(no_key=True))) != locked:
        locked = found
    return locked


def add_ancestors(model: type[models.Model], above: Mapping[Any, Collection[Any]], using: str) -> None:
    model = tree_model(model)
    below_field, above_field = link_fields(model)
    rows = links(model, using)
    pairs = ((pk, ancestor) for pk, ancestors in above.items() for ancestor in ancestors)
    rows.bulk_create(
        [rows.model(**{f"{below_field}_id": pk, f"{above_field}_id": ancestor}) for pk, ancestor in pairs],
        batch_size=5000,
    )


def remove_ancestors(model: type[models.Model], pks: Collection[Any], ancestors: Collection[Any], using: str) -> None:
    below_field, above_field = link_fields(model)
    links(model, using).filter(**{f"{below_field}__in": pks, f"{above_field}__in": ancestors}).delete()
