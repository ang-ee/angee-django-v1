"""Shows what a mutation would do, without doing it."""

from collections.abc import Iterator

import strawberry
from django.db import transaction
from graphql import get_operation_ast
from strawberry.directive import DirectiveLocation
from strawberry.extensions import SchemaExtension


@strawberry.directive(locations=[DirectiveLocation.MUTATION], description="Answer as if it were saved. Save nothing.")
def preview() -> None:
    pass


class PreviewExtension(SchemaExtension):
    """Undo everything a mutation with `@preview` wrote, once it has answered."""

    def on_execute(self) -> Iterator[None]:
        context = self.execution_context
        document = context.graphql_document
        operation = get_operation_ast(document, context.operation_name) if document else None
        if operation and any(directive.name.value == "preview" for directive in operation.directives or ()):
            with transaction.atomic():
                yield
                transaction.set_rollback(True)
        else:
            yield
