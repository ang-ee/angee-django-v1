from collections.abc import Callable, Sequence
from typing import Any

from django.conf import settings
from django.db import models

from angee.base.current_user import get_signed_in_user


class CurrentUserField(models.ForeignKey):
    """The current user, filled on creation, or on every save with `auto_now`."""

    def __init__(
        self,
        to: type[models.Model] | str = settings.AUTH_USER_MODEL,
        on_delete: Callable[..., None] = models.SET_NULL,
        *,
        auto_now: bool = False,
        **kwargs: Any,
    ) -> None:
        self.auto_now = auto_now
        # Without a default, a migration that adds the field would fill in a date, because of `auto_now`.
        defaults = {"null": True, "default": None, "editable": False, "related_name": "+"}
        super().__init__(to, on_delete, **defaults | kwargs)

    def deconstruct(self) -> tuple[str, str, Sequence[Any], dict[str, Any]]:
        name, path, args, kwargs = super().deconstruct()
        # Django leaves out what equals its own defaults, which aren't ours.
        related_name = self._related_name  # type: ignore[attr-defined]
        ours = {"null": self.null, "editable": self.editable, "related_name": related_name}
        return name, path, args, kwargs | ours | {"auto_now": self.auto_now}

    def pre_save(self, model_instance: models.Model, add: bool) -> Any:
        if self.auto_now or (add and getattr(model_instance, self.attname) is None):
            setattr(model_instance, self.name, get_signed_in_user())
        return super().pre_save(model_instance, add)
