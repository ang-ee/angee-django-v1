"""Refuses rules that don't fit the models or each other, and roles that need themselves."""

from collections.abc import Iterable, Mapping
from graphlib import CycleError, TopologicalSorter
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import FieldDoesNotExist, FieldError, ValidationError
from django.db.models import Field, ForeignKey, Model

from angee.iam.policy import (
    ADMIN,
    ANY,
    GROUP,
    SELF,
    SYSTEM,
    USER,
    Caveat,
    Definition,
    Policy,
    Relation,
    Source,
    model_of,
)
from angee.iam.query import protected_models

TYPES = {"string": str, "int": int, "bool": bool, "any": object}  # What a caveat's parameter can be.


def validate_policy(policy: Policy) -> None:
    """Refuse rules that name something that doesn't exist, or a permission that depends on itself."""
    names: dict[type[Model], str] = {}
    for caveat in policy.caveats.values():
        validate_caveat(caveat)
    validate_system(policy)
    refuse_loops(policy.implies)
    for name, definition in policy.definitions.items():
        if name == SYSTEM:
            continue
        model = model_of(name)
        if not model:
            raise ValidationError(f"There is no model for {name}.")
        protected = protected_models().get(model._meta.db_table)
        if not protected or protected._meta.app_label != name.partition("/")[0]:
            raise ValidationError(f"{name} can't have a rule: its queries aren't filtered.")
        if (other := names.setdefault(model, name)) != name:
            raise ValidationError(f"{name} and {other} are the same model.")
        for relation in definition.relations.values():
            try:
                validate_relation(policy, model, relation)
            except (FieldDoesNotExist, FieldError, ValueError, ValidationError) as error:
                reason = " ".join(error.messages) if isinstance(error, ValidationError) else error
                raise ValidationError(f"{name}, relation {relation.name}: {reason}") from None
        for permission, ways in definition.permissions.items():
            for part in {part for way in ways for part in way}:
                validate_part(policy, model, definition, permission, part)
        for method, permission in asked_by_methods(model).items():
            if permission not in definition.permissions:
                raise ValidationError(f"{name} has no permission {permission}, which the method {method} asks for.")

    used = referenced_permissions(policy)
    for model, definition in policy.by_model.items():
        concrete = {field.name for field in model._meta.concrete_fields}
        methods = set(asked_by_methods(model).values())
        for permission in sorted(definition.permissions.keys() - used - methods):
            verb, _, field = permission.partition("_")
            if verb == "view" and field in concrete:
                raise ValidationError(
                    f"{definition.name}: {permission} is not supported; field-level view masking was removed. "
                    "Move sensitive fields to a related OneToOneField model with its own `view` rule."
                )

    permissions = [(definition, name) for definition in policy.definitions.values() for name in definition.permissions]
    refuse_loops({f"{rule.name}#{name}": names_in(rule, name) for rule, name in permissions})
    refuse_loops({f"{rule.name}#{name}": asked_of_parents(policy, rule, name) for rule, name in permissions})


def validate_system(policy: Policy) -> None:
    """Refuse anything but roles in the definition of the system, and system roles that don't exist."""
    system = policy.definitions.get(SYSTEM, Definition(SYSTEM, {}, {}))
    if system.permissions or any(relation.source is not Source.ROLE for relation in system.relations.values()):
        raise ValidationError(f"{SYSTEM} can only have roles, such as `relation editor: {USER} | {GROUP}`.")
    if SYSTEM in policy.definitions and ADMIN not in system.roles:
        raise ValidationError(f"{SYSTEM} needs the role admin.")
    known = set(system.roles)
    for definition in policy.definitions.values():
        for relation in definition.relations.values():
            for role in relation.implied_by:
                if role not in known:
                    raise ValidationError(f"There is no role {role}, which {definition.name}#{relation.name} names.")


def validate_relation(policy: Policy, model: type[Model], relation: Relation) -> None:
    fields = {field.name for field in model._meta.get_fields()}
    match relation.source:
        case Source.ROLE | Source.GROUP | Source.SYSTEM if relation.name in fields:
            raise ValueError(f"the model has a field {relation.name}, so a {relation.source} needs another name")
        case Source.EVERYONE if relation.caveat:
            if relation.caveat not in policy.caveats:
                raise ValueError(f"there is no caveat {relation.caveat}")
            validate_condition(model, policy.caveats[relation.caveat].condition)
        case Source.FIELD:
            validate_field(model, relation)


def validate_field(model: type[Model], relation: Relation) -> None:
    if len(relation.types) > 1:
        raise ValueError(f"write one type, or `{USER} | {GROUP}` for a role")
    [type] = relation.types
    link: Any = model._meta.get_field(relation.name)
    if type == ANY:
        if not isinstance(link, GenericForeignKey):
            raise ValueError("it isn't a GenericForeignKey, so it can't lead to `any` record")
        return
    target = link.related_model and link.related_model._meta.concrete_model
    if not target or model_of(type) is not target:
        raise ValueError(f"the field leads to {target._meta.label if target else 'no record'}, not to {type}")
    if isinstance(link, ForeignKey) and not link.target_field.primary_key:
        raise ValueError("the field has a `to_field`, which rules can't follow")


def validate_part(policy: Policy, model: type[Model], definition: Definition, permission: str, part: str) -> None:
    """Refuse a part of a permission, such as `viewer` or `folder->view`, that means nothing."""
    type, (name, _, wanted) = definition.name, part.partition("->")
    if name in definition.permissions and not wanted:
        return
    if part == SELF:
        if model is not get_user_model():
            raise ValidationError(f"{type}: only the rule for {USER} can use `{SELF}`.")
        return
    if not (relation := definition.relations.get(name)):
        raise ValidationError(
            f"{type} has no relation {name}." if wanted else f"{type} has no permission or relation {name}."
        )
    if not wanted:
        if relation.source in (Source.FIELD, Source.SYSTEM) and relation.types != [USER]:
            raise ValidationError(f"{type}: {name} is a record, not a user. Write `{name}->{permission}`.")
        return
    if relation.source is Source.SYSTEM:
        if f"{SYSTEM}#{wanted}" not in policy.definitions.get(SYSTEM, definition).roles:
            raise ValidationError(f"{type}: {SYSTEM} has no role {wanted}.")
        return
    if relation.source is not Source.FIELD:
        raise ValidationError(f"{type}: {name} is not a link to a record.")
    if relation.types == [ANY]:  # A record without this permission gives none to its children.
        return
    if not (parent := policy.definitions.get(relation.types[0])):
        raise ValidationError(f"{type}: `{part}` needs a definition of {relation.types[0]}, and there is none.")
    if wanted not in parent.permissions:
        raise ValidationError(f"{parent.name} has no permission {wanted}.")


def asked_by_methods(model: type[Model]) -> dict[str, str]:
    """Return the permissions that methods with `@permission_required` ask for, by the name of the method."""
    methods = {name: method for base in reversed(model.__mro__) for name, method in vars(base).items()}
    return {
        name: method.permission_required for name, method in methods.items() if hasattr(method, "permission_required")
    }


def referenced_permissions(policy: Policy) -> set[str]:
    """Return every permission name referenced by another permission in `policy`."""
    parts = {
        part
        for rule in policy.definitions.values()
        for ways in rule.permissions.values()
        for way in ways
        for part in way
    }
    return {part.rpartition("->")[2] for part in parts}


def useless_permissions(policy: Policy) -> Iterable[str]:
    """Return those that look like the protection of a field, such as "notes/note: change_titel", but do nothing."""
    used = referenced_permissions(policy)
    for model, definition in policy.by_model.items():
        fields = {field.name for field in model._meta.get_fields()}
        for permission in definition.permissions.keys() - used - set(asked_by_methods(model).values()):
            verb, _, field = permission.partition("_")
            if field and (verb == "view" or verb == "change" and field not in fields):
                yield f"{definition.name}: {permission}"


def validate_caveat(caveat: Caveat) -> None:
    used = set(fields_in(caveat.condition))
    if unknown := used - set(caveat.parameters):
        raise ValidationError(f"{caveat.name}: {', '.join(sorted(unknown))} isn't among its parameters.")
    if unused := set(caveat.parameters) - used:
        raise ValidationError(f"{caveat.name}: {', '.join(sorted(unused))} isn't used.")
    for name, type in caveat.parameters.items():
        if type not in TYPES:
            raise ValidationError(f"{caveat.name}: {name} can be one of {', '.join(TYPES)}, but not {type}.")


def validate_condition(model: type[Model], condition: list[Any]) -> None:
    """Refuse a condition with a field that the model doesn't have, or with a value that the field can't have."""
    match condition:
        case ["and" | "or", *parts]:
            for part in parts:
                validate_condition(model, part)
        case [_, name, value]:
            field = model._meta.get_field(name)
            if not isinstance(field, Field) or field.is_relation and value is not None:
                raise ValueError(f"{name} can only be compared with null")
            if value is not None:
                field.clean(value, None)


def fields_in(condition: list[Any]) -> Iterable[str]:
    match condition:
        case ["and" | "or", *parts]:
            for part in parts:
                yield from fields_in(part)
        case [_, name, _]:
            yield name


def names_in(definition: Definition, permission: str) -> set[str]:
    """Return the other permissions of the same model that a permission names."""
    parts = {part for way in definition.permissions[permission] for part in way}
    return {f"{definition.name}#{part}" for part in parts & set(definition.permissions)}


def asked_of_parents(policy: Policy, definition: Definition, permission: str) -> set[str]:
    """Return the permissions that `UserAccess.evaluate` needs before this one. It goes the same way."""
    needed: set[str] = set()
    rest, model = [permission], model_of(definition.name)
    while rest and model:
        asked = rest.pop()
        for way in definition.expand(asked)[1]:
            for part in way:
                name, _, wanted = part.partition("->")
                if name in definition.permissions:
                    rest.append(name)
                elif wanted and (len(way) > 1 or not definition.relations[name].is_inherited(model, asked, wanted)):
                    rules = [policy.by_model.get(parent) for parent in definition.relations[name].parents(model)]
                    needed |= {f"{rule.name}#{wanted}" for rule in rules if rule and wanted in rule.permissions}
    return needed


def refuse_loops(graph: Mapping[str, Iterable[str]]) -> None:
    """Refuse a role or a permission that needs itself, given as {name: those it needs}."""
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        raise ValidationError(f"{error.args[1][0]} depends on itself.") from None
