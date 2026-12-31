"""The rules as Python objects. They come from a file, through `zed`, or from the database.

    caveat notes/published(status string) {
        status == "published"
    }

    definition notes/note {
        relation folder: notes/folder
        relation viewer: iam/user | iam/group#member
        relation published: iam/user:* with notes/published

        permission view = viewer + (folder->view & published)
    }

There are two ways to get `view`: `viewer` alone, or `folder->view` and `published` together.
"""

import json
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache, cached_property, reduce
from operator import and_, or_
from typing import Any

from django.apps import apps
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRel
from django.db.models import Model, Q

from angee.tree.models import TreeMixin

USER, GROUP, EVERYONE, ANY = "iam/user", "iam/group#member", "iam/user:*", "any"
SELF = "self"  # In the rule for users: the user themselves.
SYSTEM = "iam/system"  # What is above every record. It has roles, but no table.
ADMIN = f"{SYSTEM}#admin"  # The role that gives every permission. No rule has to write `system->admin`.

type Way = list[str]  # What it takes, all together: `["folder->view", "published"]`.


class Source(StrEnum):
    """What a relation stands for."""

    FIELD = "field"  # The model field of its name.
    ROLE = "role"  # Those who were given a role.
    GROUP = "group"  # The group of its name.
    SYSTEM = "system"  # The whole system, so that `system->editor` means those with that role there.
    EVERYONE = "everyone"  # All signed-in users, or only on the records where a caveat holds.


@dataclass(frozen=True)
class Relation:
    """How a record is linked to users or to another record."""

    name: str
    types: list[str]  # What the rule says after the colon.

    def __str__(self) -> str:
        return f"relation {self.name}: {' | '.join(self.types)}"

    @cached_property
    def source(self) -> Source:
        if {*self.types} - {*self.implied_by} == {USER, GROUP}:
            return Source.ROLE
        if self.types == [SYSTEM]:
            return Source.SYSTEM
        if self.types == [GROUP]:
            return Source.GROUP
        if self.types[0].split()[0] == EVERYONE:
            return Source.EVERYONE
        return Source.FIELD

    @cached_property
    def implied_by(self) -> list[str]:
        """The system roles that include this one: `viewer: iam/user | iam/group#member | iam/system#viewer`."""
        return [type for type in self.types if type.startswith(f"{SYSTEM}#")]

    @property
    def caveat(self) -> str:
        """The name of the caveat in `iam/user:* with notes/published`."""
        return self.types[0].partition(" with ")[2]

    def parents(self, model: type[Model]) -> list[type[Model]]:
        """Return the models that this relation of `model` can lead to."""
        if self.types != [ANY]:
            return [parent for type in self.types if (parent := model_of(type))]
        # A GenericForeignKey can lead to any model. Those meant declare a GenericRelation back.
        link: Any = model._meta.get_field(self.name)
        assert isinstance(link, GenericForeignKey)
        fields = [rel.field for rel in model._meta.get_fields(include_hidden=True) if isinstance(rel, GenericRel)]
        names = link.ct_field, link.fk_field
        return [field.model for field in fields if (field.content_type_field_name, field.object_id_field_name) == names]

    def is_inherited(self, model: type[Model], asked: str, permission: str) -> bool:
        """Say whether a permission comes down a tree, as in `permission view = viewer + parent->view`."""
        return issubclass(model, TreeMixin) and self.name == "parent" and asked == permission


@dataclass(frozen=True)
class Definition:
    """What gives access to the records of one model."""

    name: str  # Such as "notes/note".
    relations: dict[str, Relation]
    permissions: dict[str, list[Way]]

    @classmethod
    def from_json(cls, name: str, content: dict[str, Any]) -> Definition:
        relations = {relation["name"]: Relation(**relation) for relation in content["relations"]}
        permissions = {permission["name"]: permission["ways"] for permission in content["permissions"]}
        if not all(isinstance(type, str) for relation in relations.values() for type in relation.types):
            raise TypeError("The type of a relation must be text.")
        if not all(way for ways in permissions.values() for way in ways):
            raise TypeError("A way that needs nothing would give everyone the permission.")
        return cls(name, relations, permissions)

    @classmethod
    def closed(cls, name: str) -> Definition:
        """Return what takes the place of a rule that can't be read. Only admins may do anything."""
        model = model_of(name)
        fields = [field.name for field in model._meta.concrete_fields if not field.primary_key] if model else []
        names = ("view", "add", "change", "delete", *(f"change_{field}" for field in fields))
        return cls(name, {}, {permission: [] for permission in names}).with_admin()

    def as_json(self) -> dict[str, Any]:
        # Lists, because PostgreSQL doesn't keep the order of the keys in an object.
        return {
            "relations": [{"name": relation.name, "types": relation.types} for relation in self.relations.values()],
            "permissions": [{"name": name, "ways": ways} for name, ways in self.permissions.items()],
        }

    def __str__(self) -> str:
        """Return the definition in Zed."""
        relations = [f"    {relation}" for relation in self.relations.values()]
        permissions = [f"    permission {name} = {expression(ways)}" for name, ways in self.permissions.items()]
        between = [""] if relations and permissions else []
        return "\n".join([f"definition {self.name} {{", *relations, *between, *permissions, "}"])

    @property
    def roles(self) -> list[str]:
        """The full names of its roles, such as "notes/note#viewer"."""
        return [
            f"{self.name}#{relation.name}" for relation in self.relations.values() if relation.source is Source.ROLE
        ]

    def with_admin(self) -> Definition:
        """Return the rule with what counts for each: that `system->admin` gives every permission."""
        if self.name == SYSTEM:
            return self
        unused = SYSTEM if "system" in self.relations else "system"  # The model may have a field `system`.
        system = next((name for name, link in self.relations.items() if link.source is Source.SYSTEM), unused)
        permissions = {name: [*ways, [f"{system}->admin"]] for name, ways in self.permissions.items()}
        return Definition(self.name, self.relations | {system: Relation(system, [SYSTEM])}, permissions)

    def expand(self, permission: str) -> tuple[set[str], list[Way]]:
        """Return the permissions of this model that one includes, and the ways to get any of them.

        With `view = change + viewer` and `change = created_by`, `view` includes `view` and `change`, and the ways are
        `viewer` and `created_by`.
        """
        included: set[str] = set()
        ways: list[Way] = []
        rest = [permission]
        while rest:
            name = rest.pop(0)
            if name in included:
                continue
            included.add(name)
            for way in self.permissions.get(name, ()):
                if len(way) == 1 and way[0] in self.permissions:
                    rest += way
                elif way not in ways:
                    ways.append(way)
        return included, ways

    def leaf_parts(self, permission: str, seen: frozenset[str] = frozenset()) -> set[str]:
        """Return every relation or arrow that can contribute to `permission`, including inside `&`."""
        if permission in seen:
            return set()
        seen = seen | {permission}
        found: set[str] = set()
        for way in self.permissions.get(permission, ()):
            way_parts: set[str] = set()
            for part in way:
                if part in self.permissions:
                    if not (nested := self.leaf_parts(part, seen)):
                        break  # An unsatisfiable (`nil`) operand makes the whole `&` way unreachable.
                    way_parts |= nested
                else:
                    way_parts.add(part)
            else:
                found |= way_parts
        return found

    def is_link(self, part: str) -> bool:
        """Say whether a part of a permission leads to another record: `folder->view`, but not `system->editor`."""
        name, arrow, _ = part.partition("->")
        return bool(arrow) and self.relations[name].source is Source.FIELD

    def given_by(self, relation: str) -> set[str]:
        """Return the permissions that a relation gives: `delete` for `created_by`, in the rule for notes.

        `created_by` gives `change` and `view` too, but whoever may `delete` has those anyway, so they are left out.
        So is `add`, which is asked about the new record.
        """
        given = {
            permission
            for permission in self.permissions.keys() - {"add"}
            if any(part.partition("->")[0] == relation for part in self.leaf_parts(permission))
        }
        return {permission for permission in given if given & self.expand(permission)[0] == {permission}}

    def given_by_roles(self, roles: Collection[str]) -> set[str]:
        """Return the permissions of this model that holding any of `roles` can give."""
        names = {
            relation.name
            for relation in self.relations.values()
            if relation.source is Source.ROLE and f"{self.name}#{relation.name}" in roles
        }
        if not names:
            return set()
        return {permission for permission in self.permissions if names & self.leaf_parts(permission)}


@dataclass(frozen=True)
class Caveat:
    """A condition on the fields of a record."""

    name: str
    parameters: dict[str, str]  # The fields, with their types in Zed.
    condition: list[Any]  # `["==", "status", "published"]`. Several are joined: `["and", [...], [...]]`, or "or".

    @classmethod
    def from_json(cls, name: str, content: dict[str, Any]) -> Caveat:
        parameters = {parameter["name"]: parameter["type"] for parameter in content["parameters"]}
        return cls(name, parameters, content["condition"])

    def as_json(self) -> dict[str, Any]:
        parameters = [{"name": name, "type": type} for name, type in self.parameters.items()]
        return {"parameters": parameters, "condition": self.condition}

    def __str__(self) -> str:
        """Return the caveat in Zed."""
        parameters = ", ".join(f"{name} {type}" for name, type in self.parameters.items())
        return f"caveat {self.name}({parameters}) {{\n    {condition_as_zed(self.condition)}\n}}"

    @cached_property
    def q(self) -> Q:
        return condition_as_q(self.condition)


@dataclass(frozen=True)
class Policy:
    """Several rules together, or all of them."""

    definitions: dict[str, Definition] = field(default_factory=dict)
    caveats: dict[str, Caveat] = field(default_factory=dict)
    role_links: dict[str, set[str]] = field(default_factory=dict)  # The links stored in Role.implies.

    def __str__(self) -> str:
        return "\n\n".join(map(str, [*self.caveats.values(), *self.definitions.values()])) + "\n"

    def __or__(self, other: Policy) -> Policy:
        return Policy(
            self.definitions | other.definitions, self.caveats | other.caveats, self.role_links | other.role_links
        )

    @cached_property
    def by_model(self) -> dict[type[Model], Definition]:
        """The definitions by their model, without those whose app is gone."""
        found = ((model_of(name), definition) for name, definition in self.definitions.items())
        return {model: definition for model, definition in found if model}

    @cached_property
    def implies(self) -> dict[str, set[str]]:
        """The roles that each role implies directly, by `Role.implies` or by a rule."""
        implies = {role: others.copy() for role, others in self.role_links.items()}
        for definition in self.definitions.values():
            for relation in definition.relations.values():
                for role in relation.implied_by:
                    implies.setdefault(role, set()).add(f"{definition.name}#{relation.name}")
        return implies

    def with_implied(self, role: str) -> set[str]:
        """Return this role and all those it implies, at any depth."""
        found: set[str] = set()
        rest = [role]
        while rest:
            if (name := rest.pop()) not in found:
                found.add(name)
                rest.extend(self.implies.get(name, ()))
        return found


def expression(ways: list[Way]) -> str:
    """Return the right side of a permission in Zed: `viewer + (folder->view & published)`."""
    parts = [" & ".join(way) for way in ways]
    return " + ".join(f"({part})" if " & " in part and len(parts) > 1 else part for part in parts) or "nil"


def condition_as_zed(condition: list[Any]) -> str:
    match condition:
        case ["and" | "or" as word, *parts]:
            texts = (
                f"({text})" if part[0] in ("and", "or") else text for part in parts if (text := condition_as_zed(part))
            )
            return (" && " if word == "and" else " || ").join(texts)
        case ["==", name, bool(value)]:
            return name if value else f"!{name}"
        case [sign, name, value]:
            return f"{name} {sign} {json.dumps(value, ensure_ascii=False)}"
    raise ValueError(f"Not a condition: {condition}")


def condition_as_q(condition: list[Any]) -> Q:
    match condition:
        case ["and" | "or" as word, *parts]:
            return reduce(and_ if word == "and" else or_, map(condition_as_q, parts))
        case ["==", name, value]:
            return Q(**{name: value})
        case ["!=", name, None]:
            return ~Q(**{name: None})
        case ["!=", name, value]:
            # Django's `~Q(field=value)` matches NULL too; NULL is unknown, so it must not satisfy `!=`.
            return Q(**{f"{name}__isnull": False}) & ~Q(**{name: value})
    raise ValueError(f"Not a condition: {condition}")


def concrete_model(model: type[Model]) -> type[Model]:
    """Return the concrete model behind a model or proxy."""
    return model._meta.concrete_model or model


@cache
def model_of(type: str) -> type[Model] | None:
    """Return the model of a type such as `agents/tool_grant`, or None if there is none: its app may be gone."""
    try:
        app, name = type.split("/")
        return concrete_model(apps.get_model(app, name.replace("_", "")))
    except LookupError, ValueError:
        return None
