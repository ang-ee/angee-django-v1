from django.apps import AppConfig
from django.core import checks
from django.db.models.signals import post_migrate


class IamConfig(AppConfig):
    name = "angee.iam"

    def ready(self) -> None:
        from angee.iam.checks import check_rule_files
        from angee.iam.management import load_rules

        checks.register(check_rule_files)
        post_migrate.connect(load_rules, sender=self)
