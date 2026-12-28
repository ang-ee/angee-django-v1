from django.conf import settings
from django.urls import path
from strawberry.django.views import GraphQLView

from angee.graphql.schemas import schemas

graphql_ide = "graphiql" if settings.DEBUG else None

urlpatterns = [
    path(f"graphql/{name}/", GraphQLView.as_view(schema=schema, graphql_ide=graphql_ide))
    for name, schema in schemas.items()
]
