from django.utils.functional import classproperty
from django_compose.models import Composable

from angee.base.current_user import override
from angee.base.models import BaseModel
from angee.iam.models.grant import GrantsField


class ProtectedModel(Composable, extends=BaseModel):
    """Extends every model, so that `objects` leaves out what the current user may not view."""

    grants = GrantsField("iam.Grant")

    class Meta:
        abstract = True

    @classproperty
    def query_class(cls):
        """The class of query that `BaseQuerySet` starts with."""
        from angee.iam.query import PermissionQuery  # It imports the models.

        return PermissionQuery

    # Uniqueness counts for everyone, so a duplicate of a hidden record is refused too.
    @override(None)
    def validate_unique(self, exclude=None):
        super().validate_unique(exclude)

    @override(None)
    def validate_constraints(self, exclude=None):
        super().validate_constraints(exclude)
