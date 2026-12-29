from pathlib import Path

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import models, transaction

from angee.base.models import BaseModel
from angee.iam import zed


class Rule(BaseModel):
    """What people may do with one model, in Zed. Saving it takes effect at once, through `access.forget_access`."""

    type = models.CharField(max_length=200, unique=True, help_text="Such as `notes/note`.")
    text = models.TextField(help_text="The relations and permissions.")
    shipped_text = models.TextField(blank=True, editable=False, help_text="As in the app's `permissions.zed`.")

    def __str__(self):
        return self.type

    def clean(self):
        if not zed.model_of(self.type):
            raise ValidationError(f"There is no model for {self.type}.")
        zed.check({**self.policy(), self.type: zed.parse(self.text)})

    def save(self, *, check=True, **kwargs):
        # A rule that can't be read would stop every filtered query, so none is saved.
        if check:
            self.clean()
        super().save(**kwargs)

    @classmethod
    def policy(cls):
        """Return all rules together, as {type: definition}."""
        rules = cls.unfiltered.values_list("type", "text")
        return {type: zed.parse(text) for type, text in rules if zed.model_of(type)}

    @classmethod
    @transaction.atomic
    def load_files(cls):
        """Make the table match every app's `permissions.zed`, except for rules that were edited in the table."""
        shipped, sources = {}, {}
        for file in (Path(app.path, "permissions.zed") for app in apps.get_app_configs()):
            for type, text in zed.split(file.read_text()) if file.exists() else ():
                if not zed.model_of(type):
                    raise ValidationError(f"{file}: there is no model for {type}.")
                if other := sources.get(zed.model_of(type)):
                    raise ValidationError(f"{type} is defined twice, in {other} and {file}.")
                shipped[type], sources[zed.model_of(type)] = text, file
        cls.unfiltered.filter(text=models.F("shipped_text")).exclude(type__in=shipped).delete()
        for type, text in shipped.items():
            rule = cls.unfiltered.filter(type=type).first() or cls(type=type)
            if rule.text == rule.shipped_text:
                rule.text = text
            rule.shipped_text = text
            rule.save(check=False)  # Below, all together: a rule may need one that isn't saved yet.
        zed.check(cls.policy())
