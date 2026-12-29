"""Does a mutation once, however often it is sent."""

import json
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID

import strawberry
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Model
from django.utils import timezone
from django.utils.crypto import salted_hmac
from graphql import GraphQLError, GraphQLObjectType, GraphQLResolveInfo, get_nullable_type
from strawberry import Info
from strawberry.directive import DirectiveLocation, DirectiveValue
from strawberry.extensions import SchemaExtension
from strawberry.extensions.directives import process_directive
from strawberry_django.optimizer import optimize
from strawberry_django.queryset import run_type_get_queryset
from strawberry_django.utils.typing import get_django_definition

from angee.base.current_user import get_signed_in_user
from angee.graphql.changes import mutation_tables, written_tables
from angee.provenance.models import IdempotencyKey

KEEP = timedelta(hours=24)


@strawberry.directive(
    locations=[DirectiveLocation.FIELD],
    description="On a mutation that answers with a record: do it once, however often it is sent with this key.",
)
def idempotent(key: UUID, value: DirectiveValue[object]) -> object:
    return value


class IdempotentExtension(SchemaExtension):
    """Answer a repeated mutation with the record of the first, as it is now."""

    def resolve(self, _next: Callable[..., Any], root: Any, info: GraphQLResolveInfo, *args: str, **kwargs: Any) -> Any:
        for directive in info.field_nodes[0].directives or ():
            if directive.name.value == "idempotent":
                key = process_directive(directive, None, info)[1]["key"]
                return once(key, record_type(info), info, kwargs, lambda: _next(root, info, *args, **kwargs))
        return _next(root, info, *args, **kwargs)


def once(
    key: UUID, node: type, info: GraphQLResolveInfo, values: Mapping[str, Any], mutate: Callable[[], Model | None]
) -> Model | None:
    if not (user := get_signed_in_user()):
        raise PermissionDenied("Sign in to use @idempotent.")
    IdempotencyKey.objects.filter(created_at__lt=timezone.now() - KEEP).delete()
    said = json.dumps([info.field_name, values], sort_keys=True, default=str)
    request = salted_hmac("angee.provenance.idempotent", said, algorithm="sha256").hexdigest()
    with transaction.atomic():
        # When two arrive at once, the second waits here until the first is saved or has failed.
        sent, is_new = IdempotencyKey.objects.get_or_create(
            created_by_id=user.pk, key=key, defaults={"request": request}
        )
        if is_new:
            record = mutate()
            sent.record = "" if record is None else str(record.pk)
            sent.save(update_fields=["record"])
            return record
    if sent.request != request:
        raise bad_input("This key was already used for something else.")
    model: type[Model] = get_django_definition(node, strict=True).model
    if (written := mutation_tables.get()) is not None:
        written |= written_tables(model)  # The client may have missed the first `changed`.
    rows = model._default_manager.filter(pk=sent.record) if sent.record else model._default_manager.none()
    field = info.parent_type.fields[info.field_name].extensions["strawberry-definition"]
    return optimize(run_type_get_queryset(rows, node, Info(_raw_info=info, _field=field)), info).first()


def record_type(info: GraphQLResolveInfo) -> type:
    """Return the type of the record that the mutation answers with."""
    answer = get_nullable_type(info.return_type)
    if info.parent_type is info.schema.mutation_type and isinstance(answer, GraphQLObjectType):
        node: type = answer.extensions["strawberry-definition"].origin
        if get_django_definition(node):
            return node
    raise bad_input("@idempotent needs a mutation that answers with a record.")


def bad_input(message: str) -> GraphQLError:
    return GraphQLError(message, extensions={"code": "BAD_USER_INPUT"})
