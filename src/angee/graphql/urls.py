from django.conf import settings
from django.urls import path
from strawberry.django.views import GraphQLView

from angee.graphql.schema import schema

graphql_ide = "graphiql" if settings.DEBUG else None

urlpatterns = [path("graphql/", GraphQLView.as_view(schema=schema, graphql_ide=graphql_ide))]
