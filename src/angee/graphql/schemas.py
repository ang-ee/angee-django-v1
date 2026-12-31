"""The project's GraphQL schemas, one for each name in `GRAPHQL_SCHEMAS`."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from functools import partial
from importlib import import_module
from types import ModuleType
from typing import Any

import strawberry
from channels.db import database_sync_to_async
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import module_has_submodule
from graphql import GraphQLError, OperationType, get_operation_ast, parse
from strawberry.extensions import QueryDepthLimiter
from strawberry.schema.schema import StreamResult
from strawberry.tools import merge_types
from strawberry.types import ExecutionContext, ExecutionResult, get_object_definition
from strawberry_django.optimizer import DjangoOptimizerExtension
from strawberry_django_hasura import HasuraResource, hasura_config

from angee.base import current_user
from angee.graphql.changes import ChangedExtension
from angee.graphql.errors import explain
from angee.graphql.live import is_live, live_answers, recording_tables
from angee.graphql.preview import PreviewExtension, preview
from angee.graphql.types import describe

# Live queries have threads of their own, so that many of them reading at once don't hold up other requests.
live_threads = ThreadPoolExecutor(4, thread_name_prefix="live")


def in_thread[**P, T](
    function: Callable[P, T], executor: ThreadPoolExecutor | None = None
) -> Callable[P, Awaitable[T]]:
    call: Callable[P, Awaitable[T]] = database_sync_to_async(function, thread_sensitive=False, executor=executor)
    return call


class Schema(strawberry.Schema):
    """Runs each operation whole in one thread, because a transaction can't span several."""

    async def execute(self, *args: Any, **kwargs: Any) -> ExecutionResult:
        return await in_thread(self.execute_sync)(*args, **kwargs)

    def execute_afresh(self, *args: Any, **kwargs: Any) -> ExecutionResult:
        """Forget what was remembered about the user first, because a WebSocket stays open for hours."""
        user = current_user.get_current_user()
        assert user is not None  # The middleware has set it.
        with current_user.user_context(user):
            return self.execute_sync(*args, **kwargs)

    async def stream(self, query: str | None, *args: Any, **kwargs: Any) -> StreamResult:
        """Answer an operation sent over a WebSocket."""
        try:
            document = parse(query or "")
            operation = get_operation_ast(document, kwargs.get("operation_name"))
        except GraphQLError:
            operation = None
        if operation and operation.operation is not OperationType.SUBSCRIPTION:
            return self.answer(query, *args, **kwargs)
        if operation and is_live(self._schema, document, operation):
            read = partial(in_thread(recording_tables, live_threads), self.execute_afresh, query, *args, **kwargs)
            return live_answers(read, kwargs["context_value"]["ws"])
        return self.events(await super().stream(query, *args, **kwargs))

    async def events(self, events: StreamResult) -> StreamResult:
        """Find out again for each event what the user may see."""
        user = current_user.get_current_user()
        assert user is not None  # The middleware has set it.
        with current_user.user_context(user):
            async with aclosing(events):
                while True:
                    current_user.cache().clear()
                    event = await anext(events, None)
                    if event is None:
                        return
                    yield event

    async def answer(self, *args: Any, **kwargs: Any) -> AsyncGenerator[ExecutionResult]:
        yield await in_thread(self.execute_afresh)(*args, **kwargs)

    def process_errors(self, errors: list[GraphQLError], execution_context: ExecutionContext | None = None) -> None:
        # Not calling super(): it logs every error with the text of the request, which can hold a password.
        for error in errors:
            explain(error)


def schema_modules(name: str) -> list[ModuleType]:
    """Return the `schema/<name>.py` of every app that has one."""
    modules = []
    for app in apps.get_app_configs():
        if module_has_submodule(app.module, "schema"):
            package = import_module(f"{app.name}.schema")
            if module_has_submodule(package, name):
                modules.append(import_module(f"{package.__name__}.{name}"))
    return modules


def build_schema(name: str, modules: Iterable[ModuleType]) -> Schema:
    """Combine the `Query`, `Mutation`, `Subscription` and `types` of its modules."""
    types = [type_ for module in modules for type_ in getattr(module, "types", [])]
    found = {id(value): value for module in modules for value in vars(module).values()}.values()
    for value in found:
        definition = get_object_definition(value)
        if definition and definition.extend and value not in types:
            raise ImproperlyConfigured(f"Add {value.__name__} to `types` in {value.__module__}, or it extends nothing.")

    def root(name: str) -> type | None:
        parts = tuple(getattr(module, name) for module in modules if hasattr(module, name))
        return merge_types(name, parts) if parts else None

    query, mutation, subscription = map(root, ("Query", "Mutation", "Subscription"))
    if not query:
        raise ImproperlyConfigured(f"No app has a `Query` in its `schema/{name}.py`, and every schema needs one.")
    offered = {base for cls in (query, mutation, subscription) if cls for base in cls.__mro__}
    resources = [value for value in found if isinstance(value, HasuraResource)]
    # Rows without a table have a resource without a model.
    used = [resource for resource in resources if resource.options and offered & {resource.query, resource.mutation}]
    return Schema(
        query=query,
        mutation=mutation,
        subscription=subscription,
        types=[*types, *describe(used)],
        config=hasura_config(),
        directives=[preview],
        extensions=[
            ChangedExtension,
            PreviewExtension,
            lambda: DjangoOptimizerExtension(prefetch_custom_queryset=True),  # Uses each model's `objects`.
            lambda: QueryDepthLimiter(max_depth=10),
        ],
    )


# All files are loaded first, because an app may extend what several schemas share.
modules = {name: schema_modules(name) for name in settings.GRAPHQL_SCHEMAS}
schemas = {name: build_schema(name, found) for name, found in modules.items() if found}
if not schemas:
    raise ImproperlyConfigured(f"No app has a schema file for {settings.GRAPHQL_SCHEMAS}, named `schema/<name>.py`.")


def __getattr__(name: str) -> Schema:
    """Offer each schema by its name, as `export_schema` needs it."""
    if name in schemas:
        return schemas[name]
    raise AttributeError(f"There is no schema {name!r}. Found: {sorted(schemas)}")
