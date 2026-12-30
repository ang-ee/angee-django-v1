from typing import Any

from django.db import models

from angee.base.models import BaseModel, UnscopedManager
from angee.iam import zed


class RuleManager(UnscopedManager):
    def policy(self) -> dict[str, zed.Definition]:
        """Return all rules together, as {type: definition}."""
        return zed.read_policy(self.values_list("type", "text"))


class Rule(BaseModel):
    """What users may do with one model, in Zed. Saving it takes effect at once, through `access.forget_access`."""

    type = models.CharField(max_length=200, unique=True, help_text="Such as `notes/note`.")
    text = models.TextField(help_text="The relations and permissions.")
    shipped_text = models.TextField(blank=True, editable=False, help_text="As in the app's `permissions.zed`.")

    unscoped = RuleManager()

    def __str__(self) -> str:
        return self.type

    def clean(self) -> None:
        zed.validate_policy({**Rule.unscoped.policy(), self.type: zed.parse(self.text)})

    def save(self, **kwargs: Any) -> None:  # type: ignore[override]
        self.clean()  # A rule that can't be read would stop every filtered query, so none is saved.
        super().save(**kwargs)
