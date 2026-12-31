"""The rules in the database. `Zed` stands in front because Django has a `Permission` already."""

import logging
from typing import Any

from django.db import models, transaction

from angee.base.current_user import sudo
from angee.base.models import BaseModel, UnscopedManager
from angee.iam.models.role import Role
from angee.iam.policy import Caveat, Definition, Policy

logger = logging.getLogger(__name__)


class ZedRow(BaseModel):
    """One rule or one caveat of an app. Change it with `zed.save`, which also checks it."""

    name = models.CharField(max_length=200, unique=True)
    content = models.JSONField()
    is_edited = models.BooleanField(default=False, help_text="It was changed here, so `migrate` leaves it alone.")

    parsed_by: type[Definition] | type[Caveat]

    class Meta:
        abstract = True
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def parse(self) -> Any:
        return self.parsed_by.from_json(self.name, self.content)

    def as_zed(self) -> str:
        return str(self.parse())


class DefinitionManager(UnscopedManager["ZedDefinition"]):
    @sudo
    def policy(self) -> Policy:
        """Return all rules together. One that can't be read is left out, and so gives nobody access."""
        found: dict[type[ZedRow], dict[str, Any]] = {ZedDefinition: {}, ZedCaveat: {}}
        for model, parsed in found.items():
            for name, content in model._base_manager.using(self.db).values_list("name", "content"):
                try:
                    parsed[name] = model.parsed_by.from_json(name, content)
                except KeyError, TypeError, AttributeError:
                    logger.exception("The rule %s is damaged, so it gives nobody access.", name)
        return Policy(found[ZedDefinition], found[ZedCaveat])

    @transaction.atomic
    def write(self, changes: Policy, is_edited: bool) -> None:
        """Save these rules, and make their roles. `zed.save` checks them first."""
        for model, rows in ((ZedDefinition, changes.definitions), (ZedCaveat, changes.caveats)):
            for name, row in rows.items():
                values = {"content": row.as_json(), "is_edited": is_edited}
                model._base_manager.using(self.db).update_or_create(name=name, defaults=values)
        Role.unscoped.using(self.db).make_for(changes)


class ZedDefinition(ZedRow):
    """What gives access to the records of one model, such as `notes/note`."""

    parsed_by = Definition
    unscoped = DefinitionManager()


class ZedCaveat(ZedRow):
    """A condition that rules use, such as `notes/published`."""

    parsed_by = Caveat
