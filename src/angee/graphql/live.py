"""Live queries: a subscription to a list or record runs its query again when something it shows has changed."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

from django.db import connection
from graphql import DocumentNode, FieldNode, GraphQLSchema, OperationDefinitionNode, validate
from strawberry.channels import GraphQLWSConsumer
from strawberry.types import ExecutionResult

from angee.graphql.changes import tables_in

INTERVAL = 1  # The fewest seconds between two answers.
REREAD = 600  # Read again after this many seconds without a message, in case one was lost.


def is_live(schema: GraphQLSchema, document: DocumentNode, operation: OperationDefinitionNode) -> bool:
    """Whether this subscribes to a field that a query has too. Another subscription sends its own events."""
    (root, *_) = operation.selection_set.selections
    subscription = schema.subscription_type
    return bool(
        subscription
        and not validate(schema, document)
        and isinstance(root, FieldNode)
        and not subscription.fields[root.name.value].subscribe
    )


async def live_answers(
    read: Callable[[], Awaitable[tuple[ExecutionResult, set[str]]]], consumer: GraphQLWSConsumer
) -> AsyncGenerator[ExecutionResult]:
    """Yield the answer, and again each time it differs. `read` returns it with the tables it came from."""
    last: ExecutionResult | None = None
    tables: set[str] = set()
    while True:
        async with consumer.listen_to_channel("written", timeout=REREAD, groups=["written"]) as messages:
            answer, read_tables = await read()
            tables |= read_tables
            if last is None or (answer.data, answer.errors) != (last.data, last.errors):
                last = answer
                yield answer
            await asyncio.sleep(INTERVAL)
            async for message in messages:
                if tables.intersection(message["tables"]):
                    break


def recording_tables[**P, T](function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> tuple[T, set[str]]:
    """Return what the function returns, with the tables it read."""
    tables: set[str] = set()

    def record(execute: Callable[..., Any], sql: str, *args: Any) -> Any:
        tables.update(tables_in(sql))
        return execute(sql, *args)

    with connection.execute_wrapper(record):
        return function(*args, **kwargs), tables
