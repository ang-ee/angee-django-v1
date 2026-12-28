"""Tells the client which resources a mutation changed."""

from contextvars import ContextVar
from functools import cache

from computedfields.signals import resolver_update
from django.db import transaction
from django.db.models import F, Subquery
from django.db.models.constants import LOOKUP_SEP
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver
from strawberry.extensions import SchemaExtension
from strawberry.types.graphql import OperationType
from strawberry_django.utils.typing import get_django_definition

from angee.base.signals import rows_written
from angee.graphql.directives import Resource

written_models = ContextVar("written_models", default=None)


class ChangedExtension(SchemaExtension):
    """Add `changed` to the answer of a mutation: the names of the resources to load again."""

    models = None

    def on_execute(self):
        if self.execution_context.operation_type is not OperationType.MUTATION:
            yield
            return
        self.models = set()
        token = written_models.set(self.models)
        try:
            yield
        finally:
            written_models.reset(token)

    def get_results(self):
        if self.models is None:
            return {}
        resources = resource_models(self.execution_context.schema)
        return {"changed": sorted(name for name, models in resources.items() if models & self.models)}


@receiver([post_save, post_delete, rows_written])
def on_write(sender, **kwargs):
    add(sender)


@receiver(resolver_update)
def on_computed(model, **kwargs):
    add(model)


@receiver(m2m_changed)
def on_link(instance, model, **kwargs):
    add(type(instance), model)


def add(*models):
    if (written := written_models.get()) is not None:
        found = {related for model in models for related in with_parents(model)}
        transaction.on_commit(lambda: written.update(found))


@cache
def resource_models(schema):
    """Return the models each resource shows, including those its annotations are calculated from."""
    resources = {}
    for converted in schema.schema_converter.type_map.values():
        definition = converted.definition
        for directive in getattr(definition, "directives", None) or ():
            if isinstance(directive, Resource):
                model = get_django_definition(definition.origin, strict=True).model
                stores = [field.store for field in definition.fields if hasattr(field, "store")]
                annotations = [value for store in stores for value in (store.annotate or {}).values()]
                calculated = {related for value in annotations for related in annotation_models(model, value)}
                resources[directive.name] = with_parents(model) | calculated
    return resources


def annotation_models(model, expression):
    """Yield the models whose rows an annotation reads."""
    if isinstance(expression, F):
        for name in expression.name.split(LOOKUP_SEP):
            field = model._meta.pk if name == "pk" else model._meta.get_field(name)
            if not field.is_relation:
                break
            model = field.related_model
            yield from with_parents(model)
    elif isinstance(expression, Subquery):
        yield from with_parents(expression.query.model)
    elif hasattr(expression, "get_source_expressions"):
        for source in expression.get_source_expressions():
            yield from annotation_models(model, source)


def with_parents(model):
    return {model._meta.concrete_model, *model._meta.all_parents}
