from collections.abc import Collection

from django_compose.models import Composable

from angee.base.current_user import sudo
from angee.base.models import BaseModel
from angee.iam.models.grant import GrantsField
from angee.iam.query import PermissionQuery


class ProtectedModel(Composable, extends=BaseModel):
    """Extends every model, so that `objects` leaves out what the current user may not view."""

    grants = GrantsField("iam.Grant")
    query_class = PermissionQuery  # What `objects` starts from.

    class Meta:
        abstract = True

    # Uniqueness counts for everyone, so a duplicate of a hidden record is refused too.
    @sudo
    def validate_unique(self, exclude: Collection[str] | None = None) -> None:
        super().validate_unique(exclude)

    @sudo
    def validate_constraints(self, exclude: Collection[str] | None = None) -> None:
        super().validate_constraints(exclude)
