"""What the schema tells a client about showing a value, beyond its type."""

import strawberry
from strawberry import UNSET
from strawberry.schema_directive import Location

from angee.base.choices import Tone

strawberry.enum(Tone)


@strawberry.schema_directive(locations=[Location.OBJECT], name="resource", repeatable=True)
class Resource:
    """The lists and forms of this type are named `name`. The rest is the model's `class Meta`."""

    name: str
    model: str
    label: str | None = UNSET
    label_plural: str | None = UNSET
    icon: str | None = UNSET
    title_field: str | None = UNSET
    search_fields: list[str] | None = UNSET
    ordering: list[str] | None = UNSET
    latest_by: str | None = UNSET


@strawberry.schema_directive(locations=[Location.FIELD_DEFINITION], name="label")
class Label:
    """What people call the field, when its name in words isn't enough."""

    text: str


@strawberry.schema_directive(locations=[Location.FIELD_DEFINITION], name="widget")
class Widget:
    """The usual way to show and edit the value, when its type doesn't say."""

    name: str


@strawberry.schema_directive(
    locations=[Location.ARGUMENT_DEFINITION, Location.INPUT_FIELD_DEFINITION], name="reference"
)
class Reference:
    """The type or interface an id points to. The first one in a mutation is the record it works on."""

    type: str


@strawberry.schema_directive(locations=[Location.FIELD_DEFINITION], name="transition")
class Transition:
    """The statuses a mutation works from, and the one it leads to."""

    field: str
    from_: list[str] = strawberry.directive_field(name="from")
    to: str | None = UNSET


@strawberry.schema_directive(locations=[Location.FIELD_DEFINITION], name="destructive")
class Destructive:
    """Hard to undo, so ask first."""


@strawberry.schema_directive(locations=[Location.ENUM_VALUE], name="badge")
class Badge:
    """What the state means to the reader."""

    tone: Tone
