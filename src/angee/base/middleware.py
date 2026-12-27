from asgiref.sync import iscoroutinefunction
from django.utils.decorators import sync_and_async_middleware

from angee.base import current_user


@sync_and_async_middleware
def current_user_middleware(get_response):
    """Run each request as `request.user`. It must follow AuthenticationMiddleware."""
    if iscoroutinefunction(get_response):

        async def middleware(request):
            with current_user.override(request.user):
                return await get_response(request)

    else:

        def middleware(request):
            with current_user.override(request.user):
                return get_response(request)

    return middleware
