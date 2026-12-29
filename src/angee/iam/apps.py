from django.apps import AppConfig
from django.db.models.signals import post_migrate


class IamConfig(AppConfig):
    name = "angee.iam"

    def ready(self):
        post_migrate.connect(load_rules, sender=self)


def load_rules(sender, **kwargs):
    sender.get_model("Rule").load_files()
