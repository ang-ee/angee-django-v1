from collections.abc import Awaitable, Callable
from typing import Any

from django.http import HttpRequest
from django.http.response import HttpResponseBase
from django.utils.decorators import async_only_middleware

from angee.base import current_user

type Handler = Callable[[HttpRequest], Awaitable[HttpResponseBase]]
type ASGIApp = Callable[..., Awaitable[None]]


@async_only_middleware
def current_user_middleware(get_response: Handler) -> Handler:
    """Run each request as its user. It must follow AuthenticationMiddleware."""

    async def middleware(request: HttpRequest) -> HttpResponseBase:
        # `request.user` would query the database when first used, which async code may not do.
        with current_user.user_context(await request.auser()):
            return await get_response(request)

    return middleware


def current_user_websocket_middleware(app: ASGIApp) -> ASGIApp:
    """Run each WebSocket as the user who opened it. It must be inside the AuthMiddlewareStack of Channels."""

    async def middleware(scope: dict[str, Any], *args: Any) -> None:
        with current_user.user_context(scope["user"]):
            await app(scope, *args)

    return middleware
