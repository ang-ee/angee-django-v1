from collections.abc import Collection, Mapping
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models, router, transaction


def rebuild_ancestors(model: type[models.Model], using: str | None = None) -> None:
    """Work out all `ancestors` of a model again from `parent`.

    Needed when a model with records becomes a tree, and after a data migration that wrote `parent`. It also takes the
    models of a migration, which don't have our managers.
    """
    model = model._meta.get_field("parent").model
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
        model._meta.get_field("ancestors").remote_field.through._base_manager.using(using).all().delete()
        add_ancestors(model, above, using)


def add_ancestors(model: type[models.Model], above: Mapping[Any, Collection[Any]], using: str) -> None:
    """Store the ancestors of many records at once, given as {record: ancestors}."""
    field: Any = model._meta.get_field("ancestors")
    link, record, ancestor = field.remote_field.through, field.m2m_field_name(), field.m2m_reverse_field_name()
    link._base_manager.using(using).bulk_create(
        [link(**{f"{record}_id": pk, f"{ancestor}_id": other}) for pk, others in above.items() for other in others],
        batch_size=5000,
    )
