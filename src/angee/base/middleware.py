from django.utils.decorators import async_only_middleware

from angee.base import current_user


@async_only_middleware
def current_user_middleware(get_response):
    """Run each request as its user. It must follow AuthenticationMiddleware."""

    async def middleware(request):
        # `request.user` would query the database when first used, which async code may not do.
        with current_user.override(await request.auser()):
            return await get_response(request)

    return middleware
