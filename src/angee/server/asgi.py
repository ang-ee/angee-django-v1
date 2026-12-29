"""The project's ASGI application: Django answers HTTP, Channels answers WebSockets."""

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

http = get_asgi_application()  # Loads the apps, so it comes before importing from them.

from angee.base.middleware import current_user_websocket_middleware
from angee.graphql.routing import websocket_urlpatterns

websocket = current_user_websocket_middleware(URLRouter(websocket_urlpatterns))

application = ProtocolTypeRouter(
    {
        "http": http,
        "websocket": AllowedHostsOriginValidator(AuthMiddlewareStack(websocket)),
    }
)
