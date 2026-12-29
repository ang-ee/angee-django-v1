"""Copies the rules of every app to the `Rule` table after each `migrate`."""

from pathlib import Path
from typing import Any

from django.apps import AppConfig
from django.apps import apps as global_apps
from django.apps.registry import Apps
from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, router, transaction
from django.db.models import F, Model

from angee.iam import zed


def shipped_rules() -> dict[str, str]:
    """Return the rules in every app's `permissions.zed`, as {type: text}."""
    shipped: dict[str, str] = {}
    sources: dict[type[Model], Path] = {}
    for file in (Path(app.path, "permissions.zed") for app in global_apps.get_app_configs()):
        for type, text in zed.split(file.read_text()) if file.exists() else ():
            model = zed.model_of(type)
            if not model:
                raise ValidationError(f"{file}: there is no model for {type}.")
            if model in sources:
                raise ValidationError(f"{type} is defined twice, in {sources[model]} and {file}.")
            shipped[type], sources[model] = text, file
    return shipped


def load_rules(app_config: AppConfig, using: str = DEFAULT_DB_ALIAS, apps: Apps = global_apps, **kwargs: Any) -> None:
    """Make the table match the files, except for rules that were edited in the table."""
    try:
        Rule = apps.get_model("iam", "Rule")
    except LookupError:
        return
    if not router.allow_migrate_model(using, Rule):
        return

    shipped = shipped_rules()
    rules = Rule._base_manager.using(using)
    with transaction.atomic(using):
        rules.filter(text=F("shipped_text")).exclude(type__in=shipped).delete()
        existing = {rule.type: rule for rule in rules.all()}
        new = [Rule(type=type, text=text) for type, text in shipped.items() if type not in existing]
        changed = [rule for type, rule in existing.items() if rule.shipped_text != shipped.get(type, rule.shipped_text)]
        for rule in changed:
            if rule.text == rule.shipped_text:
                rule.text = shipped[rule.type]
        for rule in new + changed:
            rule.shipped_text = shipped[rule.type]
        rules.bulk_create(new)
        rules.bulk_update(changed, ["text", "shipped_text"])
        zed.validate_policy(zed.read_policy(rules.values_list("type", "text")))
