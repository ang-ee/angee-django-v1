from django.urls import path

from angee.graphql.consumers import GraphQLConsumer
from angee.graphql.schema import schema

websocket_urlpatterns = [path("graphql/", GraphQLConsumer.as_asgi(schema=schema))]
