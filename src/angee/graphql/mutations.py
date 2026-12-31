"""Turns a method of a model into a mutation."""

from collections.abc import Callable, Sequence
from inspect import getdoc
from typing import Annotated, Any, cast

import strawberry
from django.db.models import Choices
from django_fsm import FSMMeta
from strawberry import UNSET, Info
from strawberry.types import get_object_definition
from strawberry.types.field import StrawberryField
from strawberry_django_hasura import HasuraResource

from angee.base.fields import StateField
from angee.base.models import VersionedMixin
from angee.graphql.directives import Reference, Transition


def method_mutation(
    resource: HasuraResource, method: Callable[..., Any], *, directives: Sequence[object] = ()
) -> StrawberryField:
    """Return a mutation that calls a model method on one record of a resource."""
    node = resource.node_type
    reference = Reference(type=get_object_definition(node, strict=True).name)
    record_id = Annotated[strawberry.ID, strawberry.argument(directives=[reference])]

    def change(info: Info, id: record_id) -> Any:
        return resource.change(info, id, method)

    def change_version(info: Info, id: record_id, version: int) -> Any:
        return resource.change(info, id, method, version=version)

    if hasattr(method, "_django_fsm"):
        directives = [transition(method), *directives]
    return strawberry.mutation(
        change_version if issubclass(resource.options["model"], VersionedMixin) else change,
        graphql_type=node | None,
        description=getdoc(method),
        directives=directives,
    )


def transition(method: Callable[..., Any]) -> Transition:
    """Return `@transition` for a mutation that calls this `django-fsm` transition."""
    meta: FSMMeta | None = getattr(method, "_django_fsm", None)
    if meta is None:
        raise TypeError(f"{method} is not a django-fsm @transition.")
    choices: type[Choices] = cast(StateField, meta.field).choices_enum
    targets = {step.target for step in meta.transitions.values()}
    return Transition(
        field=meta.field.name,
        from_=[choice.name for choice in choices if meta.has_transition(choice)],
        to=choices(targets.pop()).name if len(targets) == 1 and targets <= set(choices) else UNSET,
    )
