"""The project's GraphQL schema, from the `Query`, `Mutation`, `Subscription` and `types` in each app's `schema.py`."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib import import_module

import strawberry
from channels.db import database_sync_to_async
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import module_has_submodule
from graphql import GraphQLError, OperationType, get_operation_ast, parse
from strawberry.extensions import QueryDepthLimiter
from strawberry.tools import merge_types
from strawberry.types import get_object_definition
from strawberry_django.optimizer import DjangoOptimizerExtension
from strawberry_django_hasura import HasuraResource, hasura_config

from angee.graphql.changes import ChangedExtension
from angee.graphql.errors import explain
from angee.graphql.live import is_live, live_answers, recording_tables
from angee.graphql.preview import PreviewExtension, preview
from angee.graphql.types import describe


# Live queries have threads of their own, so that many of them reading at once don't hold up other requests.
live_threads = ThreadPoolExecutor(4, thread_name_prefix="live")


def in_thread(function, executor=None):
    return database_sync_to_async(function, thread_sensitive=False, executor=executor)


class Schema(strawberry.Schema):
    """Runs each operation whole in one thread, because a transaction can't span several."""

    async def execute(self, *args, **kwargs):
        return await in_thread(self.execute_sync)(*args, **kwargs)

    async def stream(self, query, *, operation_name=None, **kwargs):
        """Answer an operation sent over a WebSocket."""
        kwargs["operation_name"] = operation_name
        try:
            document = parse(query)
            operation = get_operation_ast(document, operation_name)
        except GraphQLError:
            operation = None
        if operation and operation.operation is not OperationType.SUBSCRIPTION:
            return self.answer(query, **kwargs)
        if operation and is_live(self._schema, document, operation):
            read = partial(in_thread(recording_tables, live_threads), self.execute_sync, query, **kwargs)
            return live_answers(read, kwargs["context_value"]["ws"])
        return await super().stream(query, **kwargs)

    async def answer(self, *args, **kwargs):
        yield await self.execute(*args, **kwargs)

    def process_errors(self, errors, execution_context=None):
        # Not calling super(): it logs every error with the text of the request, which can hold a password.
        for error in errors:
            explain(error)


modules = [
    import_module(f"{app.name}.schema")
    for app in apps.get_app_configs()
    if app.name != __package__ and module_has_submodule(app.module, "schema")
]

types = [type_ for module in modules for type_ in getattr(module, "types", [])]

found = {id(value): value for module in modules for value in vars(module).values()}
# Rows without a table have a resource without a model.
describe([value for value in found.values() if isinstance(value, HasuraResource) and value.options])

for value in found.values():
    definition = get_object_definition(value)
    if definition and definition.extend and value not in types:
        raise ImproperlyConfigured(f"Add {value.__name__} to `types` in {value.__module__}, or it extends nothing.")


def roots(name):
    """Combine the classes with this name from every `schema.py`."""
    found = tuple(getattr(module, name) for module in modules if hasattr(module, name))
    return merge_types(name, found) if found else None


if not (query := roots("Query")):
    raise ImproperlyConfigured("No app has a `Query` in its `schema.py`, and GraphQL needs one.")

schema = Schema(
    query=query,
    mutation=roots("Mutation"),
    subscription=roots("Subscription"),
    types=types,
    config=hasura_config(),
    directives=[preview],
    extensions=[ChangedExtension, PreviewExtension, DjangoOptimizerExtension, lambda: QueryDepthLimiter(max_depth=10)],
)
