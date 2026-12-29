from django.conf import settings
from django.db import models

from angee.base.current_user import get_signed_in_user


class CurrentUserField(models.ForeignKey):
    """The current user, filled on creation, or on every save with `auto_now`."""

    def __init__(self, to=settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, *, auto_now=False, **kwargs):
        self.auto_now = auto_now
        # Without a default, a migration that adds the field would fill in a date, because of `auto_now`.
        defaults = {"null": True, "default": None, "editable": False, "related_name": "+"}
        super().__init__(to, on_delete, **defaults | kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, kwargs | {"auto_now": self.auto_now}

    def pre_save(self, model_instance, add):
        if self.auto_now or (add and getattr(model_instance, self.attname) is None):
            setattr(model_instance, self.name, get_signed_in_user())
        return super().pre_save(model_instance, add)
