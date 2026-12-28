import logging

import strawberry
from django.core.exceptions import NON_FIELD_ERRORS, ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db.models import ProtectedError, RestrictedError
from django.forms.utils import ErrorList
from django_fsm import TransitionNotAllowed
from graphql import GraphQLError
from ool import ConcurrentUpdate

logger = logging.getLogger(__name__)


class Schema(strawberry.Schema):
    """Gives Django's errors a code the client can act on. Unexpected errors are logged and their details hidden."""

    def process_errors(self, errors, execution_context=None):
        # Not calling super(): it logs every error with the text of the request, which can hold a password.
        for error in errors:
            match error.original_error:
                case None | GraphQLError():  # The query itself is wrong, and GraphQL has said why.
                    pass
                case ValidationError() as invalid:
                    found = invalid.update_error_dict({})
                    fields = {name: ErrorList(errors).get_json_data() for name, errors in found.items()}
                    form = fields.pop(NON_FIELD_ERRORS, [])
                    error.message = "Some values are not valid."
                    error.extensions = {"code": "VALIDATION", "validationErrors": fields, "formErrors": form}
                case ConcurrentUpdate():
                    error.message = "Someone else changed this while you were editing."
                    error.extensions = {"code": "STALE_REVISION"}
                case ObjectDoesNotExist():
                    error.extensions = {"code": "NOT_FOUND"}
                case PermissionDenied():
                    error.extensions = {"code": "PERMISSION_DENIED"}
                case TransitionNotAllowed():
                    error.message = "This isn't possible in the current status."
                    error.extensions = {"code": "BAD_USER_INPUT"}
                case ProtectedError() | RestrictedError():
                    error.message = "Other records still use this."
                    error.extensions = {"code": "BAD_USER_INPUT"}
                case unexpected:
                    logger.error("Unexpected error at %s", error.path, exc_info=unexpected)
                    error.message = "Something went wrong."
                    error.extensions = {"code": "INTERNAL"}
