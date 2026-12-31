"""Finds schema files that no schema uses."""

import ast
from collections.abc import Iterator, Sequence
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from pkgutil import iter_modules
from typing import Any

from django.apps import AppConfig, apps
from django.conf import settings
from django.core import checks
from django.utils.module_loading import module_has_submodule
from strawberry.types import get_object_definition

ROOTS = {"Query", "Mutation", "Subscription"}


@checks.register
def check_schema_files(app_configs: Sequence[AppConfig] | None, **kwargs: Any) -> Iterator[checks.CheckMessage]:
    for app in app_configs or apps.get_app_configs():
        if not module_has_submodule(app.module, "schema"):
            continue
        package = import_module(f"{app.name}.schema")
        if not hasattr(package, "__path__"):
            if any(get_object_definition(getattr(package, root, None)) for root in ROOTS):
                yield checks.Error(
                    f"{package.__name__} is a file, so no schema uses it.",
                    hint=f"Move it into a folder: schema/{settings.GRAPHQL_SCHEMAS[0]}.py.",
                    id="graphql.E001",
                )
            continue
        for file in iter_modules(package.__path__, f"{package.__name__}."):
            name = file.name.rpartition(".")[2]
            if name not in settings.GRAPHQL_SCHEMAS and defines_schema(file.name):
                yield checks.Warning(
                    f"{file.name} belongs to no schema.",
                    hint=f"Add '{name}' to GRAPHQL_SCHEMAS, or correct the name of the file.",
                    id="graphql.W001",
                )


def defines_schema(module: str) -> bool:
    """Whether a module has a class such as `Query`. Importing it could change what the schemas share."""
    spec = find_spec(module)
    if not spec or not spec.origin:  # A folder without `__init__.py`.
        return False
    source = ast.parse(Path(spec.origin).read_bytes())
    return any(isinstance(node, ast.ClassDef) and node.name in ROOTS for node in source.body)
