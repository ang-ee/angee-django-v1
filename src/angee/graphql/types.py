"""Copies what a model says about itself into its GraphQL type."""

from inspect import cleandoc

import strawberry
import strawberry_django
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.utils.text import camel_case_to_spaces
from django_compose.models import declaration_of
from strawberry import UNSET
from strawberry.annotation import StrawberryAnnotation
from strawberry.types import get_object_definition

from angee.base.models import VersionedMixin
from angee.graphql.directives import Badge, Label, Reference, Resource, Widget


def model_type(model, **kwargs):
    """`strawberry_django.type`, named after the app and model, with the facts from the model's fields."""
    fields = {field.name: field for field in model._meta.get_fields()}
    names = {"name": type_name(model._meta.app_label, model)}
    if (declaration := declaration_of(model)) and declaration.__doc__:
        names["description"] = cleandoc(declaration.__doc__)

    def decorator(cls):
        for field in fields.values():
            if choices := getattr(field, "choices_enum", None):
                choices_type(choices)

        cls = strawberry_django.type(model, **names | kwargs)(cls)
        for field in get_object_definition(cls, strict=True).fields:
            if field.python_name == "id":
                field.django_name, field.type_annotation = "sqid", StrawberryAnnotation(strawberry.ID)
            elif model_field := fields.get(field.django_name):
                field.directives = [*field.directives, *field_directives(model_field)]
        return cls

    return decorator


def field_directives(field):
    if (label := str(getattr(field, "verbose_name", ""))) and label != field.name.replace("_", " "):
        yield Label(text=label)
    if widget := getattr(field, "widget", None):
        yield Widget(name=widget)


def choices_type(choices):
    """Make an enum of Django choices, with their labels as descriptions and their tones as badges."""
    if hasattr(choices, "__strawberry_definition__"):
        return
    app = apps.get_containing_app_config(choices.__module__).label
    strawberry.enum(choices, name=type_name(app, choices))
    for value, choice in zip(choices.__strawberry_definition__.values, choices, strict=True):
        value.description = str(choice.label)
        if tone := getattr(choice, "tone", None):
            value.directives = (Badge(tone=tone),)


def type_name(app, cls):
    """Return the app and class name in one word, such as `NotesNote` or `NotesNoteStatus`."""
    return "".join(part.capitalize() for part in app.split("_")) + cls.__qualname__.replace(".", "")


def describe(resources):
    """Add what the models say to the type and the forms of each resource."""
    types = {resource.options["model"]: get_object_definition(resource.node_type).name for resource in resources}
    for resource in resources:
        model = resource.options["model"]
        describe_type(resource)
        describe_form(resource.insert_input_type, model, types)
        describe_form(resource.set_input_type, model, types)
        for lines in resource.nested_inserts:
            describe_form(resource.nested_input_types[lines.relation], lines.model, types)
        if resource.set_input_type and issubclass(model, VersionedMixin):
            require_version(resource)


def describe_form(form, model, types):
    """Add `@reference` to the links in a form."""
    for field in get_object_definition(form, strict=True).fields if form else ():
        if field.python_name != "id":
            linked = model._meta.get_field(field.python_name).related_model
            if linked in types:
                field.directives = [*field.directives, Reference(type=types[linked])]


def require_version(resource):
    """Make the client send the version it read with every update."""
    fields = {field.python_name: field for field in get_object_definition(resource.set_input_type).fields}
    if "version" not in fields:
        raise ImproperlyConfigured(f"{resource.name} must list 'version' as updatable, because its model is versioned.")
    fields["version"].type_annotation = StrawberryAnnotation(int)


def describe_type(resource):
    options, listed = resource.options["model"]._meta, resource.options
    title = options.title_field
    search = options.search_fields or [name for name in [title] if name in listed["filterable"]]
    if missing := set(search) - set(listed["filterable"]):
        raise ImproperlyConfigured(f"{resource.name} must list its search fields as filterable: {sorted(missing)}")

    label, plural = str(options.verbose_name), str(options.verbose_name_plural)
    default = camel_case_to_spaces(options.object_name)
    definition = get_object_definition(resource.node_type, strict=True)
    definition.directives = [
        *definition.directives,
        Resource(
            name=resource.name,
            model=options.label,
            label=label if label != default else UNSET,
            label_plural=plural if plural != f"{label}s" else UNSET,
            icon=options.icon or UNSET,
            title_field=title or UNSET,
            search_fields=search or UNSET,
            ordering=[name for name in options.ordering if name.lstrip("-") in listed["sortable"]] or UNSET,
            latest_by=options.get_latest_by or UNSET,
        ),
    ]
