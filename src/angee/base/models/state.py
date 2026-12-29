from typing import Any

from django.db import models


class StateMixin(models.Model):
    """Let `refresh_from_db()` reload protected state fields."""

    class Meta:
        abstract = True

    def refresh_from_db(self, *args: Any, **kwargs: Any) -> None:
        self._refreshing = True  # `StateDescriptor` reads it.
        try:
            super().refresh_from_db(*args, **kwargs)
        finally:
            del self._refreshing
