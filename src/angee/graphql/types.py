"""Copies what a model says about itself into its GraphQL type."""

from collections.abc import Callable, Collection, Iterator, Mapping
from typing import Any

import strawberry
import strawberry_django
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Choices, Field, Model
from django.db.models.expressions import OrderBy
from django.utils.text import camel_case_to_spaces
from strawberry import UNSET
from strawberry.annotation import StrawberryAnnotation
from strawberry.types import get_object_definition
from strawberry.types.enum import has_enum_definition
from strawberry_django.fields.field import StrawberryDjangoField
from strawberry_django_hasura import HasuraResource

from angee.base.models import VersionedMixin
from angee.graphql.directives import Badge, Label, Reference, Resource, Widget


def model_type[T](model: type[Model], **kwargs: Any) -> Callable[[type[T]], type[T]]:
    """`strawberry_django.type`, named after the app and model, with the facts from the model's fields."""
    fields = {field.name: field for field in model._meta.get_fields() if isinstance(field, Field)}
    kwargs.setdefault("name", type_name(model._meta.app_label, model))

    def decorator(cls: type[T]) -> type[T]:
        cls = strawberry_django.type(model, **kwargs)(cls)
        for field in get_object_definition(cls, strict=True).fields:
            if not isinstance(field, StrawberryDjangoField):
                continue
            name = field.django_name
            if field.python_name == name == "id":
                if "sqid" not in fields:
                    raise ImproperlyConfigured(
                        f"{model._meta.label} has no `sqid`. Name the field that clients may see as its id: "
                        '`id: strawberry.ID = strawberry_django.field(field_name="uuid")`.'
                    )
                field.django_name, field.type_annotation = "sqid", StrawberryAnnotation(strawberry.ID)
            elif name and (model_field := fields.get(name)):
                field.directives = [*field.directives, *field_directives(model_field)]
        return cls

    return decorator


def field_directives(field: Field) -> Iterator[object]:
    if (label := str(getattr(field, "verbose_name", ""))) and label != field.name.replace("_", " "):
        yield Label(text=label)
    if widget := getattr(field, "widget", None):
        yield Widget(name=widget)


def name_enums() -> None:
    """Make an enum of the choices of every model, before anything else gives them a name."""
    for model in apps.get_models():
        for field in model._meta.fields:
            choices = getattr(field, "choices_enum", None)
            if choices and not has_enum_definition(choices):
                app = apps.get_containing_app_config(choices.__module__) or model._meta.app_config
                choices_type(choices, app.label)


def choices_type(choices: type[Choices], app: str) -> None:
    """Make an enum of Django choices, with their labels as descriptions and their tones as badges."""
    strawberry.enum(choices, name=type_name(app, choices))
    values = choices.__strawberry_definition__.values  # type: ignore[attr-defined]
    for value, choice in zip(values, choices, strict=True):
        value.description = str(choice.label)
        if tone := getattr(choice, "tone", None):
            value.directives = (Badge(tone=tone),)


def type_name(app: str, cls: type) -> str:
    """Return the app and class name in one word, such as `NotesNote` or `NotesNoteStatus`."""
    return "".join(part.capitalize() for part in app.split("_")) + cls.__qualname__.replace(".", "")


def describe(resources: Collection[HasuraResource]) -> list[type]:
    """Add what the models say to the forms of each resource, and return it for their types."""
    types = {
        resource.options["model"]: get_object_definition(resource.node_type, strict=True).name for resource in resources
    }
    for resource in resources:
        model = resource.options["model"]
        describe_form(resource.insert_input_type, model, types)
        describe_form(resource.set_input_type, model, types)
        for lines in resource.nested_inserts:
            describe_form(resource.nested_input_types[lines.relation], lines.model, types)
        if resource.set_input_type and issubclass(model, VersionedMixin):
            require_version(resource)
    return [describe_type(resource) for resource in resources]


def describe_form(form: type | None, model: type[Model], types: Mapping[type[Model], str]) -> None:
    """Add `@reference` to the links in a form."""
    links = {field.name: field.related_model for field in (*model._meta.fields, *model._meta.many_to_many)}
    for field in get_object_definition(form, strict=True).fields if form else ():
        described = any(isinstance(directive, Reference) for directive in field.directives)
        linked = links.get(field.python_name)
        if linked and linked in types and not described:
            field.directives = [*field.directives, Reference(type=types[linked])]


def require_version(resource: HasuraResource) -> None:
    """Make the client send the version it read with every update."""
    fields = {field.python_name: field for field in get_object_definition(resource.set_input_type, strict=True).fields}
    if "version" not in fields:
        raise ImproperlyConfigured(f"{resource.name} must list 'version' as updatable, because its model is versioned.")
    fields["version"].type_annotation = StrawberryAnnotation(int)


def describe_type(resource: HasuraResource) -> type:
    """Return an extension that adds `@resource` in one schema only, because others may share the type."""
    options, listed = resource.options["model"]._meta, resource.options
    definition = get_object_definition(resource.node_type, strict=True)
    shown = [field.python_name for field in definition.fields]
    title = options.title_field if options.title_field in shown else None
    search = [name for name in options.search_fields or [title] if name in listed["filterable"]]
    label, plural = str(options.verbose_name), str(options.verbose_name_plural)
    default = camel_case_to_spaces(options.object_name)
    ordering = [name for name in map(order_name, options.ordering) if name.lstrip("-") in listed["sortable"]]
    facts = Resource(
        name=resource.name,
        model=options.label,
        label=label if label != default else UNSET,
        label_plural=plural if plural != f"{label}s" else UNSET,
        icon=options.icon or UNSET,
        title_field=title or UNSET,
        search_fields=[name.replace("__", ".") for name in search] or UNSET,
        ordering=ordering or UNSET,
        latest_by=options.get_latest_by if options.get_latest_by in shown else UNSET,
    )
    return strawberry.type(type(definition.name, (), {}), name=definition.name, extend=True, directives=[facts])


def order_name(order: object) -> str:
    """Return `-title` for `F("title").desc()`, and an empty name for an order that isn't by one field."""
    if isinstance(order, OrderBy):
        return f"-{order_name(order.expression)}" if order.descending else order_name(order.expression)
    return order if isinstance(order, str) else getattr(order, "name", "")
