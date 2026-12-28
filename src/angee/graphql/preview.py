"""Shows what a mutation would do, without doing it."""

import strawberry
from django.db import transaction
from graphql import get_operation_ast
from strawberry.directive import DirectiveLocation
from strawberry.extensions import SchemaExtension


@strawberry.directive(locations=[DirectiveLocation.MUTATION], description="Answer as if it were saved. Save nothing.")
def preview():
    pass


class PreviewExtension(SchemaExtension):
    """Undo everything a mutation with `@preview` wrote, once it has answered."""

    def on_execute(self):
        context = self.execution_context
        operation = get_operation_ast(context.graphql_document, context.operation_name)
        if operation and any(directive.name.value == "preview" for directive in operation.directives or ()):
            with transaction.atomic():
                yield
                transaction.set_rollback(True)
        else:
            yield
