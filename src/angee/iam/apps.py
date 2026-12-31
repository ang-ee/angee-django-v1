from typing import Any

from django.apps import AppConfig
from django.core import checks
from django.db.models.signals import m2m_changed, post_delete, post_migrate, post_save


class IamConfig(AppConfig):
    name = "angee.iam"

    def ready(self) -> None:
        from angee.base.signals import rows_written
        from angee.iam.access import forget_access
        from angee.iam.models.protected import CheckedModel
        from angee.iam.writes import check_links

        checks.register(check_rule_files)
        checks.register(check_database_policy, checks.Tags.database)
        post_migrate.connect(load_rules, sender=self)

        # A global listener makes Django load unrelated rows for deletes and many-to-many writes.
        for model in self.apps.get_models():
            owners = model._meta.concrete_model, *model._meta.all_parents
            affects_access = any(owner._meta.app_label in ("auth", "iam") for owner in owners)
            if affects_access:
                for signal in (post_save, post_delete, rows_written):
                    signal.connect(forget_access, sender=model)
            for field in model._meta.many_to_many:
                through = field.remote_field.through
                if affects_access:
                    m2m_changed.connect(forget_access, sender=through)
                if through._meta.auto_created and issubclass(model, CheckedModel):
                    m2m_changed.connect(check_links, sender=through)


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
