"""Reports which tables were written, to the client that wrote them and to the pages that show them."""

from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from typing import Any
from weakref import WeakKeyDictionary

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from computedfields.signals import resolver_update
from django.apps import apps
from django.db import connection, router, transaction
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import Model
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver
from strawberry.extensions import SchemaExtension
from strawberry.schema import BaseSchema
from strawberry.types.base import StrawberryObjectDefinition
from strawberry.types.graphql import OperationType
from strawberry_django.utils.typing import get_django_definition

from angee.base.signals import rows_written
from angee.graphql.directives import Resource

mutation_tables: ContextVar[set[str] | None] = ContextVar("mutation_tables", default=None)


class ChangedExtension(SchemaExtension):
    """Add `changed` to the answer of a mutation: the names of the resources to load again."""

    tables: set[str] | None = None

    def on_execute(self) -> Iterator[None]:
        if self.execution_context.operation_type is not OperationType.MUTATION:
            yield
            return
        self.tables = set()
        with mutation_tables.set(self.tables):
            yield

    def get_results(self) -> dict[str, Any]:
        if (written := self.tables) is None:
            return {}
        resources = resource_tables(self.execution_context.schema)
        return {"changed": sorted(name for name, tables in resources.items() if tables & written)}


@cache
def resource_tables(schema: BaseSchema) -> dict[str, set[str]]:
    """Return the tables each resource reads, including those its annotations are calculated from."""
    resources = {}
    for converted in schema.schema_converter.type_map.values():
        definition = converted.definition
        if not isinstance(definition, StrawberryObjectDefinition):
            continue
        for directive in definition.directives or ():
            if isinstance(directive, Resource):
                model = get_django_definition(definition.origin, strict=True).model
                stores = [field.store for field in definition.fields if hasattr(field, "store")]
                annotations = [value for store in stores for value in (store.annotate or {}).values()]
                rows = model._base_manager.annotate(**{f"value_{n}": value for n, value in enumerate(annotations)})
                resources[directive.name] = tables_in(str(rows.query))
    return resources


def tables_in(sql: str) -> set[str]:
    return {table for table in all_tables() if connection.ops.quote_name(table) in sql}


@cache
def all_tables() -> set[str]:
    return {model._meta.db_table for model in apps.get_models(include_auto_created=True)}


@cache
def written_tables(model: type[Model]) -> set[str]:
    """Return the tables a write to this model can change: also its parents', and those of its many-to-many links."""
    options = model._meta
    links: list[Any] = [field for field in options.get_fields(include_hidden=True) if field.many_to_many]
    throughs = [getattr(link, "through", None) or link.remote_field.through for link in links]
    return {related._meta.db_table for related in (options.concrete_model, *options.all_parents, *throughs)}


@dataclass(eq=False)
class Report:
    """The tables of one write, to report when its transaction commits.

    Only Django's list of `on_commit` hooks holds on to it. So after a rollback, it is gone from `waiting` too.
    """

    tables: set[str]
    waiting: WeakKeyDictionary[Report, None]

    def __call__(self) -> None:
        """Send one message for this write and all later ones. The first one of a transaction reports them all."""
        reports = list(self.waiting)
        if self not in reports:
            return
        tables: set[str] = set()
        for report in reports[reports.index(self) :]:
            del self.waiting[report]
            tables |= report.tables
        if (mutation := mutation_tables.get()) is not None:
            mutation |= tables
        async_to_sync(get_channel_layer().group_send)("written", {"type": "written", "tables": list(tables)})


# For each database connection, the reports of the writes that aren't committed yet, in order.
unreported: WeakKeyDictionary[BaseDatabaseWrapper, WeakKeyDictionary[Report, None]] = WeakKeyDictionary()


@receiver([post_save, post_delete, m2m_changed, rows_written])
def on_write(sender: type[Model], using: str, action: str | None = None, **kwargs: Any) -> None:
    if action and (action.startswith("pre_") or kwargs.get("pk_set") == set()):
        return
    waiting = unreported.setdefault(transaction.get_connection(using), WeakKeyDictionary())
    report = Report(written_tables(sender), waiting)
    waiting[report] = None
    transaction.on_commit(report, using=using, robust=True)


@receiver(resolver_update)
def on_computed(model: type[Model], using: str | None = None, **kwargs: Any) -> None:
    on_write(model, using or router.db_for_write(model))
