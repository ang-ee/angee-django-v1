"""The rules in the database. `Zed` stands in front because Django has a `Permission` already."""

import logging
from collections import defaultdict
from typing import Any

from django.db import models
from django.db.models.functions import JSONObject
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from angee.base.current_user import sudo
from angee.base.models import BaseModel, UnscopedManager
from angee.iam.models.role import Role
from angee.iam.policy import SYSTEM, Caveat, Definition, Policy
from angee.iam.validation import refuse_loops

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
    def lock_policy(self) -> None:
        """Serialize rule and role edits so two valid changes can't make a cycle together."""
        # The system rule belongs to every project. Only the first migrate runs before it exists.
        self.select_for_update().filter(name=SYSTEM).exists()

    @sudo
    def policy(self) -> Policy:
        """Return all rules together. One that can't be read gives only admins access."""

        def rows(model: type[models.Model], name: str, content: Any) -> models.QuerySet[Any]:
            rows = model._base_manager.using(self.db).order_by()
            return rows.values_list(models.Value(model.__name__), name, content)

        # One query, so that an edit can't come between the tables.
        links = rows(Role.implies.through, "from_role__name", JSONObject(implies="to_role__name"))
        stored = rows(ZedDefinition, "name", "content").union(rows(ZedCaveat, "name", "content"), links, all=True)
        definitions: dict[str, Definition] = {}
        caveats: dict[str, Caveat] = {}
        role_links: dict[str, set[str]] = defaultdict(set)
        for table, name, content in stored.order_by("name"):
            try:
                match table:
                    case "ZedDefinition":
                        definitions[name] = Definition.from_json(name, content)
                    case "ZedCaveat":
                        caveats[name] = Caveat.from_json(name, content)
                    case _:
                        role_links[name].add(content["implies"])
            except KeyError, TypeError, AttributeError:
                logger.exception("The rule %s is damaged, so only admins have access.", name)
                if table == "ZedDefinition":
                    definitions[name] = Definition.closed(name)
        return Policy(definitions, caveats, role_links)

    def write(self, changes: Policy, is_edited: bool) -> None:
        """Save the checked rules and their roles in the caller's transaction."""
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


@receiver(m2m_changed, sender="iam.Role_implies")
def check_role_links(action: str, pk_set: set[int] | None, using: str, **kwargs: Any) -> None:
    # Django sends both signals in the same transaction, whichever side of the relation changed.
    rules = ZedDefinition.unscoped.db_manager(using)
    if action == "pre_add" and pk_set:
        rules.lock_policy()
    elif action == "post_add" and pk_set:
        refuse_loops(rules.policy().implies)
