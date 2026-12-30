"""Reads rules written in Zed, the language of SpiceDB.

definition notes/note {
    // One type: the field of that name.
    relation created_by: auth/user
    // Another field or path, and a condition.
    relation open_folder: notes/folder // folder where folder.is_open = true
    // Several types: granted, by sharing the record.
    relation viewer: auth/user | auth/group#member
    // Any type: a GenericForeignKey.
    relation parent: any

    permission view = viewer + created_by + open_folder->view
}
"""

import ast
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from graphlib import CycleError, TopologicalSorter
from typing import Any

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRel
from django.core.exceptions import FieldDoesNotExist, FieldError, ValidationError
from django.db.models import ForeignKey, Model, Q
from django.db.models.constants import LOOKUP_SEP

from angee.tree.models import TreeMixin

DEFINITION = re.compile(r"^definition (\S+) \{\n(.*?)^\}", re.M | re.S)
RELATION = re.compile(r"relation (\w+): (\S+(?: \| \S+)*)(?: // (.+))?")
PERMISSION = re.compile(r"permission (\w+) = ([^/]+)(?://.*)?")
SOURCE = re.compile(r"(?:the (?P<name>\w+) (?P<kind>group|role)|(?P<path>[\w.]+))?(?:(?:^| )where (?P<where>.+))?")
CONDITION = re.compile(r"([\w.]+) (!?=) (\S+)")
VALUES: dict[str, Any] = {"true": True, "false": False, "null": None, '""': ""}


@dataclass(frozen=True)
class Relation:
    """One relation of a rule, and where it comes from. Without a path or a holder, it is granted."""

    types: tuple[str, ...]
    path: str  # Such as "folder__company".
    holder: tuple[str, str] | None  # Such as ("role", "admin"), for `// the admin role`.
    where: Q

    @property
    def is_generic(self) -> bool:
        return self.types == ("any",)

    def parents(self, model: type[Model]) -> list[type[Model]]:
        """Return the models that this relation of `model` can lead to."""
        if not self.is_generic:
            return [parent for type in self.types if (parent := model_of(type))]
        # A GenericForeignKey can lead to any model. Those meant declare a GenericRelation back.
        link = field_at(model, self.path)
        fields = [rel.field for rel in model._meta.get_fields(include_hidden=True) if isinstance(rel, GenericRel)]
        names = link.ct_field, link.fk_field
        return [field.model for field in fields if (field.content_type_field_name, field.object_id_field_name) == names]

    def is_inherited(self, model: type[Model], asked: ast.expr, permission: str) -> bool:
        """Say whether a permission comes down a tree, as in `permission view = viewer + parent->view`."""
        follows_tree = issubclass(model, TreeMixin) and self.path == "parent" and not self.where
        return follows_tree and self.parents(model) == [model] and ast.dump(asked) == ast.dump(ast.Name(permission))


@dataclass(frozen=True)
class Definition:
    """A rule that has been read: its relations and permissions by name."""

    relations: dict[str, Relation]
    permissions: dict[str, ast.expr]

    def expand(self, expression: ast.expr) -> tuple[set[str], list[ast.expr]]:
        """Return the permissions of this model that an expression includes, and the other parts of the sum.

        With `view = change + viewer` and `change = created_by`, `view` includes the permissions `view` and
        `change`, and has the parts `viewer` and `created_by`.
        """
        permissions: set[str] = set()
        parts: dict[str, ast.expr] = {}
        rest = [expression]
        while rest:
            match rest.pop(0):
                case ast.BinOp(left, ast.Add(), right):
                    rest += [left, right]
                case ast.Name(name) if name not in self.relations:
                    if name in self.permissions and name not in permissions:
                        rest.append(self.permissions[name])
                    permissions.add(name)
                case part:
                    parts[ast.dump(part)] = part  # The same part may come from several permissions.
        return permissions, list(parts.values())


def read_policy(rules: Iterable[tuple[str, str]]) -> dict[str, Definition]:
    """Return the definitions for pairs of a type and its text, as {type: definition}. Skip those of removed apps."""
    policy = {}
    for type, text in rules:
        if model_of(type):
            try:
                policy[type] = parse(text)
            except ValidationError as error:
                raise ValidationError(f"{type}: {error.message}") from None
    return policy


def split(text: str) -> list[tuple[str, str]]:
    """Return the (type, text) of each definition in a file."""
    if rest := re.sub(r"//.*", "", DEFINITION.sub("", text)).strip():
        raise ValidationError(f"Not a definition: {rest.splitlines()[0]}")
    return DEFINITION.findall(text)


@cache
def parse(text: str) -> Definition:
    """Return the definition for the text of a rule: the lines between the braces."""
    relations: dict[str, Relation] = {}
    permissions: dict[str, ast.expr] = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        relation, permission = RELATION.fullmatch(line), PERMISSION.fullmatch(line)
        if (match := relation or permission) and match[1] in relations | permissions:
            raise ValidationError(f"{match[1]} is written twice.")
        if relation:
            relations[relation[1]] = parse_relation(*relation.groups())
        elif permission:
            permissions[permission[1]] = parse_expression(permission[2])
        elif line.startswith("// fields:"):
            raise ValidationError("Permissions for single fields don't work yet.")
        elif not line.startswith("//"):
            raise ValidationError(f"Neither a relation nor a permission: {line}")
    return Definition(relations, permissions)


def parse_relation(name: str, type_list: str, comment: str | None) -> Relation:
    source = SOURCE.fullmatch(comment or "")
    if not source:
        raise ValidationError(f"{name}: expected `// path where field = value`, not {comment}")
    types = tuple(type_list.split(" | "))
    holder = (source["kind"], source["name"]) if source["name"] else None
    path = source["path"] or (name if len(types) == 1 and not holder else "")
    where = Q()
    for condition in filter(None, (source["where"] or "").split(", ")):
        if not (match := CONDITION.fullmatch(condition)):
            raise ValidationError(f"{name}: expected `field = value`, not {condition}")
        field, sign, value = match.groups()
        same = Q(**{lookup(field): VALUES.get(value, value)})
        where &= same if sign == "=" else ~same
    return Relation(types, lookup(path), holder, where)


def parse_expression(text: str) -> ast.expr:
    """Return Python's syntax tree. Zed's operators exist in Python with the same precedence, `->` as a dot."""
    if re.search(r"[.#]", text):  # Python would read a link, and a comment.
        raise ValidationError(f"Not an expression: {text}")
    try:
        tree = ast.parse(text.strip().replace("->", "."), mode="eval").body
    except SyntaxError:
        raise ValidationError(f"Not an expression: {text}") from None
    for node in ast.walk(tree):
        match node:
            case ast.Name() | ast.Attribute(ast.Name()) | ast.BinOp(op=ast.Add() | ast.BitAnd()):
                pass
            case ast.expr():
                raise ValidationError(f"Only names, `+`, `&` and `->` may be used: {text}")
    return tree


def lookup(path: str) -> str:
    return path.replace(".", LOOKUP_SEP)


def field_at(model: type[Model], path: str) -> Any:
    """Return the last field of a path such as `project__company`."""
    for name in path.split(LOOKUP_SEP):
        field: Any = model._meta.get_field(name)
        model = field.related_model
    return field


@cache
def model_of(type: str) -> type[Model] | None:
    """Return the model of a type such as `agents/tool_grant`, or None if there is none: its app may be gone."""
    try:
        app, name = type.split("#")[0].split("/")
        return apps.get_model(settings.AUTH_USER_MODEL if type == "auth/user" else f"{app}.{name.replace('_', '')}")
    except LookupError, ValueError:
        return None


def validate_policy(policy: Mapping[str, Definition]) -> None:
    """Refuse rules that name something that doesn't exist, or a permission that depends on itself."""
    types: dict[type[Model], str] = {}
    for type, definition in policy.items():
        if not (model := model_of(type)):
            raise ValidationError(f"There is no model for {type}.")
        if (other := types.setdefault(model, type)) != type:
            raise ValidationError(f"{type} and {other} are the same model.")
        for name, relation in definition.relations.items():
            try:
                validate_relation(model, relation)
            except (FieldDoesNotExist, FieldError, ValueError) as error:
                raise ValidationError(f"{type}, relation {name}: {error}") from None
        for name, expression in definition.permissions.items():
            validate_permission(policy, type, name, expression)

    permissions = [(type, name) for type, definition in policy.items() for name in definition.permissions]
    refuse_loops(
        {(type, name): {(type, other) for other in included(policy[type], name)} for type, name in permissions}
    )
    refuse_loops({(type, name): asked_of_parents(policy, type, name) for type, name in permissions})


def validate_relation(model: type[Model], relation: Relation) -> None:
    model._base_manager.filter(relation.where)
    if relation.is_generic:
        if not isinstance(model._meta.get_field(relation.path), GenericForeignKey):
            raise ValueError(f"{relation.path} is not a GenericForeignKey, so it can't lead to `any` record")
    elif relation.path:
        targets = {model_of(type) for type in relation.types}
        if None in targets:
            raise ValueError(f"there is no model for {' | '.join(relation.types)}")
        field = field_at(model, relation.path)
        target = model if relation.path == "id" else field.related_model
        if targets != {target}:
            raise ValueError(f"the field {field.name} leads to {target}")
        if isinstance(field, ForeignKey) and not field.target_field.primary_key:
            raise ValueError(f"the field {field.name} has a `to_field`, which rules can't follow")


def validate_permission(policy: Mapping[str, Definition], type: str, name: str, expression: ast.expr) -> None:
    definition = policy[type]
    nodes = list(ast.walk(expression))
    followed = {node.value for node in nodes if isinstance(node, ast.Attribute)}
    for node in nodes:
        match node:
            case ast.Attribute(ast.Name(relation), permission):
                link = definition.relations.get(relation)
                if not link or not link.path:
                    raise ValidationError(f"{type}: {relation} is not a link to a record.")
                for parent in parent_types(policy, type, link, permission):
                    if parent not in policy or permission not in policy[parent].permissions:
                        raise ValidationError(f"{parent} has no permission or relation {permission}.")
            case ast.Name(other) if other in definition.relations and node not in followed:
                held = definition.relations[other]
                if held.path and held.types not in (("auth/user",), ("auth/group#member",)):
                    raise ValidationError(f"{type}: {other} is a record, not a user. Write `{other}->{name}`.")
            case ast.Name(other) if other not in definition.relations | definition.permissions and other != "nil":
                raise ValidationError(f"{type} has no permission or relation {other}.")


def parent_types(policy: Mapping[str, Definition], type: str, link: Relation, permission: str) -> list[str]:
    """Return the types that a link leads to."""
    model = model_of(type)
    if not link.is_generic or not model:
        return list(link.types)
    models = link.parents(model)  # One without this permission gives none to its children.
    return [other for other in policy if model_of(other) in models and permission in policy[other].permissions]


def included(definition: Definition, name: str) -> set[str]:
    """Return the other permissions of the same model that a permission names."""
    names = {node.id for node in ast.walk(definition.permissions[name]) if isinstance(node, ast.Name)}
    return names & set(definition.permissions)


def asked_of_parents(policy: Mapping[str, Definition], type: str, name: str) -> set[tuple[str, str]]:
    """Return the permissions that `Access.evaluate` needs before this one. It goes the same way."""
    definition, model = policy[type], model_of(type)
    needed: set[tuple[str, str]] = set()
    rest: list[ast.expr] = [ast.Name(name)]
    while rest and model:
        expression = rest.pop()
        for part in definition.expand(expression)[1]:
            match part:
                case ast.BinOp(left, ast.BitAnd(), right):
                    rest += [left, right]
                case ast.Attribute(ast.Name(relation), permission):
                    link = definition.relations[relation]
                    if not link.is_inherited(model, expression, permission):
                        needed |= {(parent, permission) for parent in parent_types(policy, type, link, permission)}
    return needed


def refuse_loops(graph: Mapping[tuple[str, str], Iterable[tuple[str, str]]]) -> None:
    """Refuse a permission that needs itself, given as {(type, permission): those it needs}."""
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        type, name = error.args[1][0]
        raise ValidationError(f"{type}: {name} depends on itself.") from None
