from typing import Any

from django.apps import AppConfig
from django.core import checks
from django.db.models.signals import post_migrate


class IamConfig(AppConfig):
    name = "angee.iam"

    def ready(self) -> None:
        checks.register(check_rule_files)
        checks.register(check_database_policy, checks.Tags.database)
        post_migrate.connect(load_rules, sender=self)


# These import only when they run, so that a web process never loads the parser for Zed.


def check_rule_files(**kwargs: Any) -> list[checks.CheckMessage]:
    from angee.iam.checks import check_rule_files

    return check_rule_files(**kwargs)


def check_database_policy(**kwargs: Any) -> list[checks.CheckMessage]:
    from angee.iam.checks import check_database_policy

    return check_database_policy(**kwargs)


def load_rules(**kwargs: Any) -> None:
    from angee.iam.management import load_rules

    load_rules(**kwargs)
