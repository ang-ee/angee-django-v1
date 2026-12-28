"""Reports which tables were written, to the client that wrote them and to the pages that show them."""

from contextvars import ContextVar
from functools import cache, partial
from weakref import WeakValueDictionary

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from computedfields.signals import resolver_update
from django.apps import apps
from django.db import connection, transaction
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver
from strawberry.extensions import SchemaExtension
from strawberry.types.graphql import OperationType
from strawberry_django.utils.typing import get_django_definition

from angee.base.signals import rows_written
from angee.graphql.directives import Resource

mutation_tables = ContextVar("mutation_tables", default=None)


class ChangedExtension(SchemaExtension):
    """Add `changed` to the answer of a mutation: the names of the resources to load again."""

    tables = None

    def on_execute(self):
        if self.execution_context.operation_type is not OperationType.MUTATION:
            yield
            return
        self.tables = set()
        with mutation_tables.set(self.tables):
            yield

    def get_results(self):
        if self.tables is None:
            return {}
        resources = resource_tables(self.execution_context.schema)
        return {"changed": sorted(name for name, tables in resources.items() if tables & self.tables)}


@cache
def resource_tables(schema):
    """Return the tables each resource reads, including those its annotations are calculated from."""
    resources = {}
    for converted in schema.schema_converter.type_map.values():
        definition = converted.definition
        for directive in getattr(definition, "directives", None) or ():
            if isinstance(directive, Resource):
                model = get_django_definition(definition.origin, strict=True).model
                stores = [field.store for field in definition.fields if hasattr(field, "store")]
                annotations = [value for store in stores for value in (store.annotate or {}).values()]
                rows = model._base_manager.annotate(**{f"value_{n}": value for n, value in enumerate(annotations)})
                resources[directive.name] = tables_in(str(rows.query))
    return resources


def tables_in(sql):
    return {table for table in all_tables() if connection.ops.quote_name(table) in sql}


@cache
def all_tables():
    return {model._meta.db_table for model in apps.get_models(include_auto_created=True)}


@cache
def written_tables(model):
    """Return the tables a write to this model can change: also its parents', and those of its many-to-many links."""
    options = model._meta
    links = [field for field in options.get_fields(include_hidden=True) if field.many_to_many]
    throughs = [getattr(link, "through", None) or link.remote_field.through for link in links]
    return {related._meta.db_table for related in (options.concrete_model, *options.all_parents, *throughs)}


class Tables(set):
    """The tables written in one transaction."""


# Each connection's unreported tables. Only Django's `on_commit` holds on to them, so they are gone after a rollback.
unreported = WeakValueDictionary()


@receiver([post_save, post_delete, m2m_changed, rows_written])
def on_write(sender, **kwargs):
    tables = unreported.setdefault(id(transaction.get_connection()), Tables())
    tables |= written_tables(sender)
    transaction.on_commit(partial(report, tables), robust=True)


@receiver(resolver_update)
def on_computed(model, **kwargs):
    on_write(model)


def report(tables):
    """Report everything at the first call after a commit, and nothing at the others."""
    if tables:
        written = list(tables)
        tables.clear()
        if (mutation := mutation_tables.get()) is not None:
            mutation.update(written)
        async_to_sync(get_channel_layer().group_send)("written", {"type": "written", "tables": written})
