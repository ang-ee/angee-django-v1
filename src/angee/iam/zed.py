"""Reads and saves rules in Zed, the language of SpiceDB. No request needs it: the database holds what it read."""

import json
from collections.abc import Iterable
from itertools import chain
from typing import Any

from django.core.exceptions import ValidationError
from django.db import router, transaction
from lark import Lark, Transformer, UnexpectedInput, v_args

from angee.iam.models import ZedDefinition
from angee.iam.policy import Caveat, Definition, Policy, Relation, Way
from angee.iam.validation import validate_policy

GRAMMAR = r"""
    start: (caveat | definition)*

    definition: "definition" TYPE "{" (relation | permission)* "}"
    relation: "relation" NAME ":" allowed ("|" allowed)*
    allowed: ANY | EVERYONE ["with" TYPE] | TYPE ["#" NAME]
    permission: "permission" NAME "=" _expression
    _expression: _part | either | both
    either: _part ("+" _part)+
    both: _part ("&" _part)+
    _part: reference | nil | "(" _expression ")"
    reference: NAME ["->" NAME]
    nil: "nil"

    caveat: "caveat" TYPE "(" [parameter ("," parameter)*] ")" "{" _condition "}"
    parameter: NAME NAME
    _condition: _any | any_of
    any_of: _any ("||" _any)+
    _any: _one | all_of
    all_of: _one ("&&" _one)+
    _one: compare | yes | no | "(" _condition ")"
    compare: NAME SIGN VALUE
    yes: NAME
    no: "!" NAME

    TYPE: /[a-z]\w*\/[a-z]\w*/
    EVERYONE.2: "iam/user:*"
    ANY.2: /any\b/
    NAME: /[a-z_]\w*/i
    SIGN: "==" | "!="
    VALUE.2: /"(\\.|[^"\\])*"|-?\d+|(true|false|null)\b/
    %ignore /\s+/
    %ignore /\/\/.*/
    %ignore /\/\*(.|\n)*?\*\//
"""
MANY = 100  # `(a + b) & (c + d) & …` doubles with every bracket.


@v_args(inline=True)
class ZedTransformer(Transformer):
    """Makes the objects of `policy` from what the grammar has found."""

    TYPE = EVERYONE = ANY = NAME = SIGN = str
    VALUE = staticmethod(json.loads)

    def start(self, *items: Definition | Caveat) -> Policy:
        return Policy(
            by_name(item for item in items if isinstance(item, Definition)),
            by_name(item for item in items if isinstance(item, Caveat)),
        )

    def definition(self, name: str, *lines: Relation | tuple[str, list[Way]]) -> Definition:
        relations = [line for line in lines if isinstance(line, Relation)]
        permissions = [line for line in lines if not isinstance(line, Relation)]
        names = [*(relation.name for relation in relations), *(permission for permission, _ in permissions)]
        if twice := {line for line in names if names.count(line) > 1}:
            raise ValidationError(f"{name}: {', '.join(sorted(twice))} is written twice.")
        return Definition(name, {relation.name: relation for relation in relations}, dict(permissions))

    def relation(self, name: str, *types: str) -> Relation:
        return Relation(name, list(types))

    def allowed(self, type: str, more: str | None = None) -> str:
        if not more:
            return type
        return f"{type} with {more}" if type.endswith("*") else f"{type}#{more}"

    def permission(self, name: str, ways: list[Way]) -> tuple[str, list[Way]]:
        return name, ways

    def either(self, *parts: list[Way]) -> list[Way]:
        return unique(chain(*parts))

    def both(self, *parts: list[Way]) -> list[Way]:
        """Multiply out the brackets: there are two ways to get `(a + b) & c`, `a & c` and `b & c`."""
        ways: list[Way] = [[]]
        for part in parts:
            ways = unique(unique(left + right) for left in ways for right in part)
            if len(ways) > MANY:
                raise ValidationError(f"A permission has more than {MANY} ways to get it. Split it into several.")
        return ways

    def nil(self) -> list[Way]:
        return []

    def reference(self, name: str, permission: str | None) -> list[Way]:
        return [[f"{name}->{permission}" if permission else name]]

    def caveat(self, name: str, *found: Any) -> Caveat:
        *parameters, condition = found
        return Caveat(name, dict(filter(None, parameters)), condition)

    def parameter(self, name: str, type: str) -> tuple[str, str]:
        return name, type

    def any_of(self, *parts: list[Any]) -> list[Any]:
        return ["or", *parts]

    def all_of(self, *parts: list[Any]) -> list[Any]:
        return ["and", *parts]

    def compare(self, name: str, sign: str, value: Any) -> list[Any]:
        return [sign, name, value]

    def yes(self, name: str) -> list[Any]:
        return ["==", name, True]

    def no(self, name: str) -> list[Any]:
        return ["==", name, False]


def unique[T](items: Iterable[T]) -> list[T]:
    found: list[T] = []
    for item in items:
        if item not in found:
            found.append(item)
    return found


def by_name[T: (Definition, Caveat)](items: Iterable[T]) -> dict[str, T]:
    found: dict[str, T] = {}
    for item in items:
        if item.name in found:
            raise ValidationError(f"{item.name} is written twice.")
        found[item.name] = item
    return found


PARSER = Lark(GRAMMAR, parser="lalr", transformer=ZedTransformer())


def parse(text: str) -> Policy:
    """Return the definitions and caveats in a text."""
    try:
        policy: Policy = PARSER.parse(text)  # type: ignore[assignment]
    except UnexpectedInput as error:
        rest = "".join(text.splitlines()[error.line - 1 : error.line])[error.column - 1 :]
        raise ValidationError(f"Line {error.line} can't be read from here on: {rest or 'the end'}") from None
    return policy


def save(text: str) -> None:
    """Change the definitions and caveats in a text, all together. Refuse them if they don't fit the other rules."""
    changes, using = parse(text), router.db_for_write(ZedDefinition)
    rules = ZedDefinition.unscoped.db_manager(using)
    with transaction.atomic(using):
        rules.lock_policy()
        validate_policy(rules.policy() | changes)
        rules.write(changes, is_edited=True)
