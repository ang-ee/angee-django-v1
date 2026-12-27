"""The settings that `angee.base` reads."""

from enum import StrEnum

from django.conf import settings


class PublicId(StrEnum):
    """What `public_id` is. A sqid is valid in one database only; UUIDs can move between systems."""

    SQID = "sqid"
    """Calculated from an integer primary key."""

    UUID7 = "uuid7"
    """A UUIDv7 column beside an integer primary key."""

    PRIMARY_KEY = "primary_key"
    """The primary key itself, a UUIDv7. Rows then have no `id`, so always use `pk`."""


PUBLIC_ID = PublicId(settings.ANGEE_PUBLIC_ID)
