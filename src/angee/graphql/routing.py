from django.urls import path

from angee.graphql.consumers import GraphQLConsumer
from angee.graphql.schemas import schemas

websocket_urlpatterns = [
    path(f"graphql/{name}/", GraphQLConsumer.as_asgi(schema=schema)) for name, schema in schemas.items()
]
