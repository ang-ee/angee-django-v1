from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django.http.response import HttpResponseBase
from django.utils.decorators import async_only_middleware

from angee.base import current_user
from angee.base.middleware import Handler
from angee.iam.access import access_of


@async_only_middleware
def access_middleware(get_response: Handler) -> Handler:
    """Read all that the current user may do before the request is handled. It must follow `base`'s middleware.

    After that, `is_superuser`, and `has_perm` for a whole model, need no query, which async code may not do.
    """
    read_access = sync_to_async(access_of)

    async def middleware(request: HttpRequest) -> HttpResponseBase:
        user = current_user.get_current_user()
        assert user is not None  # `base` has set it.
        await read_access(user)
        return await get_response(request)

    return middleware
