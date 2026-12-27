from django.db import models

from angee.base.fields import StateField


class StateMixin(models.Model):
    """Let `refresh_from_db()` reload protected state fields."""

    class Meta:
        abstract = True

    def refresh_from_db(self, using=None, fields=None, from_queryset=None):
        for field in self._meta.concrete_fields:
            if isinstance(field, StateField) and (fields is None or field.name in fields):
                self.__dict__.pop(field.name, None)
        super().refresh_from_db(using=using, fields=fields, from_queryset=from_queryset)
