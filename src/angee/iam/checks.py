from collections.abc import Sequence
from typing import Any

from django.apps import AppConfig
from django.core.checks import CheckMessage, Error, Warning
from django.core.exceptions import ValidationError
from django.db import DatabaseError, router

from angee.base.current_user import sudo
from angee.iam.management import shipped_policy
from angee.iam.models import ZedCaveat, ZedDefinition
from angee.iam.policy import SYSTEM, Policy, model_of
from angee.iam.validation import useless_permissions, validate_policy


def check_rule_files(app_configs: Sequence[AppConfig] | None, **kwargs: Any) -> list[CheckMessage]:
    """Find mistakes in `permissions.zed` before `migrate` changes anything."""
    try:
        policy = shipped_policy()
        validate_policy(policy)
    except ValidationError as error:
        return [Error(message, id="iam.E001") for message in error.messages]
    hint = (
        "A permission named `change_` and a field protects changing that field. "
        "To hide sensitive fields from some users, put them on a related OneToOneField model with its own `view` rule."
    )
    return [
        Warning(f"{name} does nothing. It protects no field, and nothing else uses it.", hint=hint, id="iam.W001")
        for name in sorted(useless_permissions(policy))
    ]


@sudo
def check_database_policy(
    app_configs: Sequence[AppConfig] | None, databases: Sequence[str], **kwargs: Any
) -> list[CheckMessage]:
    """Find database rules and role links that no longer fit the models or the files."""
    try:
        shipped = shipped_policy()
        validate_policy(shipped)
    except ValidationError:  # The file check reports this.
        return []
    messages: list[CheckMessage] = []
    for using in databases:
        if not router.allow_migrate_model(using, ZedDefinition):
            continue
        try:
            definitions, caveats = (
                {row.name: row.parse() for row in model.unscoped.using(using).filter(is_edited=True)}
                for model in (ZedDefinition, ZedCaveat)
            )
            role_links = ZedDefinition.unscoped.db_manager(using).policy().role_links
        except DatabaseError:  # This `migrate` makes the tables, or changes them.
            continue
        except (KeyError, TypeError, AttributeError) as error:
            messages.append(
                Error(f"An edited rule is damaged: {error!r}. Save it again with `zed.save`.", id="iam.E002")
            )
            continue
        definitions = {name: rule for name, rule in definitions.items() if name == SYSTEM or model_of(name)}
        try:
            validate_policy(shipped | Policy(definitions, caveats, role_links))
        except ValidationError as error:
            names = ", ".join([*definitions, *caveats])
            hint = f"These were edited in the database: {names}. Correct them with `zed.save`." if names else None
            messages += (Error(message, hint=hint, id="iam.E002") for message in error.messages)
    return messages
