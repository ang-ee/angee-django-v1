"""The rules as a graph: what gives each permission, and where the relations lead. Only admins see any."""

import strawberry
import strawberry_django
from strawberry import auto
from strawberry_django_hasura import hasura_resource

from angee.graphql.types import model_type
from angee.iam import models
from angee.iam.policy import Source

strawberry.enum(Source, name="ZedRelationSource")


@strawberry.type
class ZedRelation:
    name: str
    types: list[str]
    source: Source


@strawberry.type
class ZedPermission:
    name: str
    ways: list[list[str]] = strawberry.field(description="Each is one way to get it, and needs all that it lists.")


@model_type(models.ZedDefinition)
class ZedDefinition:
    id: auto
    name: auto
    is_edited: auto

    @strawberry_django.field(only=["name", "content"])
    def relations(self, root: strawberry.Parent[models.ZedDefinition]) -> list[ZedRelation]:
        relations = root.parse().with_admin().relations.values()
        return [ZedRelation(name=relation.name, types=relation.types, source=relation.source) for relation in relations]

    @strawberry_django.field(only=["name", "content"])
    def permissions(self, root: strawberry.Parent[models.ZedDefinition]) -> list[ZedPermission]:
        return [ZedPermission(name=name, ways=ways) for name, ways in root.parse().with_admin().permissions.items()]

    @strawberry_django.field(only=["name", "content"])
    def zed(self, root: strawberry.Parent[models.ZedDefinition]) -> str:
        return root.as_zed()


definitions = hasura_resource(
    ZedDefinition,
    model=models.ZedDefinition,
    name="iam_zed_definitions",
    id_column="sqid",
    filterable=["id", "name"],
    sortable=["name"],
    aggregatable=[],
    insert=False,
    update=False,
    delete=False,
)


@strawberry.type
class Query(definitions.query):
    pass
