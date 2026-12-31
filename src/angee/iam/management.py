"""Copies the rules of every app to the database after each `migrate`."""

import sys
from pathlib import Path
from typing import Any, TextIO

from django.apps import AppConfig
from django.apps import apps as global_apps
from django.apps.registry import Apps
from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, router, transaction

from angee.base.current_user import sudo
from angee.iam import zed
from angee.iam.models import Role, ZedCaveat, ZedDefinition
from angee.iam.policy import Policy
from angee.iam.validation import refuse_loops


def shipped_policy() -> Policy:
    """Return the rules in every app's `permissions.zed`."""
    shipped = Policy()
    for file in (Path(app.path, "permissions.zed") for app in global_apps.get_app_configs()):
        try:
            policy = zed.parse(file.read_text()) if file.exists() else Policy()
        except ValidationError as error:
            raise ValidationError(f"{file}: {error.message}") from None
        if twice := {*shipped.definitions, *shipped.caveats} & {*policy.definitions, *policy.caveats}:
            raise ValidationError(f"{file}: another app has {', '.join(sorted(twice))} already.")
        shipped |= policy
    return shipped


@sudo
def load_rules(
    app_config: AppConfig,
    using: str = DEFAULT_DB_ALIAS,
    apps: Apps = global_apps,
    stdout: TextIO = sys.stdout,
    **kwargs: Any,
) -> None:
    """Make the tables match the files, except for the rules that were edited there."""
    try:
        apps.get_model("iam", "ZedDefinition")
    except LookupError:  # After `migrate iam zero`.
        return
    if not router.allow_migrate_model(using, ZedDefinition):
        return

    shipped = shipped_policy()
    with transaction.atomic(using):
        rules = ZedDefinition.unscoped.db_manager(using)
        rules.lock_policy()
        changes = Policy()
        for model, files, changed in (
            (ZedDefinition, shipped.definitions, changes.definitions),
            (ZedCaveat, shipped.caveats, changes.caveats),
        ):
            rows = model.unscoped.using(using)
            rows.filter(is_edited=False).exclude(name__in=files).delete()
            stored = {row.name: row for row in rows}
            for name, rule in files.items():
                row = stored.get(name)
                if row is None or not row.is_edited and row.content != rule.as_json():
                    changed[name] = rule
                elif row.is_edited and row.content != rule.as_json():
                    stdout.write(f"  {name} was edited here, so it stays as it is. The app's own version differs.\n")
        rules.write(changes, is_edited=False)
        policy = rules.policy()
        # Recreate any rule role that was deleted from the database, even when its rule didn't change.
        Role.unscoped.using(using).make_for(policy)
        refuse_loops(policy.implies)
