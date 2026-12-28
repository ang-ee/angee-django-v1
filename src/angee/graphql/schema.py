"""The project's GraphQL schema, made from the `Query`, `Mutation` and `types` in each app's `schema.py`."""

from importlib import import_module

from django.apps import apps
from django.utils.module_loading import module_has_submodule
from strawberry.extensions import QueryDepthLimiter
from strawberry.tools import merge_types
from strawberry_django.optimizer import DjangoOptimizerExtension
from strawberry_django_hasura import HasuraResource, hasura_config

from angee.graphql.changes import ChangedExtension
from angee.graphql.errors import Schema
from angee.graphql.preview import PreviewExtension, preview
from angee.graphql.types import describe

modules = [
    import_module(f"{app.name}.schema")
    for app in apps.get_app_configs()
    if app.name != __package__ and module_has_submodule(app.module, "schema")
]

found = {id(value): value for module in modules for value in vars(module).values()}
describe([value for value in found.values() if isinstance(value, HasuraResource)])

schema = Schema(
    query=merge_types("Query", tuple(module.Query for module in modules if hasattr(module, "Query"))),
    mutation=merge_types("Mutation", tuple(module.Mutation for module in modules if hasattr(module, "Mutation"))),
    types=[type_ for module in modules for type_ in getattr(module, "types", [])],
    config=hasura_config(),
    directives=[preview],
    extensions=[ChangedExtension, PreviewExtension, DjangoOptimizerExtension, lambda: QueryDepthLimiter(max_depth=10)],
)
