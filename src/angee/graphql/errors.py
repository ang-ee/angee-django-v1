import logging

from django.core.exceptions import NON_FIELD_ERRORS, ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db.models import ProtectedError, RestrictedError
from django.forms.utils import ErrorList
from django_fsm import TransitionNotAllowed
from graphql import GraphQLError
from ool import ConcurrentUpdate
from strawberry.schema.exceptions import CannotGetOperationTypeError

logger = logging.getLogger(__name__)


def explain(error: GraphQLError) -> None:
    """Give a Django error a code the client can act on. An unexpected one is logged and its details hidden."""
    if error.extensions:  # Whoever raised it gave it a code.
        return
    match error.original_error:
        case None | GraphQLError() | CannotGetOperationTypeError() if not error.path:
            pass  # The query itself is wrong, and the client is told why.
        case ValidationError() as invalid:
            found = invalid.update_error_dict({})
            fields = {name: ErrorList(errors).get_json_data() for name, errors in found.items()}
            form = fields.pop(NON_FIELD_ERRORS, [])
            error.message = "Some values are not valid."
            error.extensions = {"code": "VALIDATION", "validationErrors": fields, "formErrors": form}
        case ConcurrentUpdate():
            error.message = "Someone else changed this while you were editing."
            error.extensions = {"code": "STALE_REVISION"}
        case ObjectDoesNotExist() as missing:
            # Django raises the model's own `DoesNotExist`, with the name of the class in its text.
            text = str(missing) if type(missing) is ObjectDoesNotExist else ""
            error.message = text or "This doesn't exist."
            error.extensions = {"code": "NOT_FOUND"}
        case PermissionDenied() as denied:
            error.message = str(denied) or "You don't have permission to do this."
            error.extensions = {"code": "PERMISSION_DENIED"}
        case TransitionNotAllowed():
            error.message = "This isn't possible in the current status."
            error.extensions = {"code": "BAD_USER_INPUT"}
        case ProtectedError() | RestrictedError():
            error.message = "Other records still use this."
            error.extensions = {"code": "BAD_USER_INPUT"}
        case unexpected:
            logger.error("Unexpected error at %s", error.path, exc_info=unexpected or error)
            error.message = "Something went wrong."
            error.extensions = {"code": "INTERNAL"}
