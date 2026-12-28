"""The project's GraphQL schema, made from the `Query`, `Mutation` and `types` in each app's `schema.py`."""

from importlib import import_module

import strawberry
from asgiref.sync import ThreadSensitiveContext, sync_to_async
from django.apps import apps
from django.db import close_old_connections
from django.utils.module_loading import module_has_submodule
from strawberry.extensions import QueryDepthLimiter
from strawberry.tools import merge_types
from strawberry_django.optimizer import DjangoOptimizerExtension
from strawberry_django_hasura import HasuraResource, hasura_config

from angee.graphql.changes import ChangedExtension
from angee.graphql.errors import explain
from angee.graphql.preview import PreviewExtension, preview
from angee.graphql.types import describe


class Schema(strawberry.Schema):
    """Runs queries and mutations as Django runs a view, and explains Django's errors to the client."""

    async def execute(self, *args, **kwargs):
        """Run the whole operation in one thread, because a database transaction can't span several."""

        def run():
            close_old_connections()
            try:
                return self.execute_sync(*args, **kwargs)
            finally:
                close_old_connections()

        async with ThreadSensitiveContext():
            return await sync_to_async(run)()

    def process_errors(self, errors, execution_context=None):
        # Not calling super(): it logs every error with the text of the request, which can hold a password.
        for error in errors:
            explain(error)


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
