from importlib import import_module

from django.apps import AppConfig


class GraphQLConfig(AppConfig):
    name = "angee.graphql"

    def ready(self):
        import_module("angee.graphql.changes")  # Every process reports its writes, also a background worker.
        import_module("angee.graphql.checks")
        import_module("angee.graphql.types").name_enums()
