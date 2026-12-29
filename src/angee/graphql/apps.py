from django.apps import AppConfig


class GraphQLConfig(AppConfig):
    name = "angee.graphql"

    def ready(self) -> None:
        # `changes` is loaded here so that every process reports its writes, also a background worker.
        from angee.graphql import changes, checks
        from angee.graphql.types import name_enums

        name_enums()
