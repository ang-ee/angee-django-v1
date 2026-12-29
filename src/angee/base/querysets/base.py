from computedfields.models import active_resolver, preupdate_dependent, update_computedfields, update_dependent
from django.core.exceptions import FieldError
from django.db import models, transaction
from django.db.models.sql import Query

from angee.base.current_user import override
from angee.base.querysets.stamped import StampedQuerySet
from angee.base.signals import rows_written

# A computed value is the same for everyone, so it is calculated from all records, whoever saves.
active_resolver._compute = override(None)(active_resolver._compute)
active_resolver._bulk_updater = override(None)(active_resolver._bulk_updater)


class BaseQuerySet(StampedQuerySet):
    """Also keep computed fields correct when many rows are written at once."""

    def __init__(self, model=None, query=None, using=None, hints=None):
        if query is None:
            query = model.query_class(model)
        super().__init__(model, query, using, hints)

    def update(self, **values):
        fields = {self.model._meta.get_field(name).name for name in values}
        if computed := fields & set(active_resolver.get_computedfields(self.model)):
            raise FieldError(f"Computed fields cannot be updated: {', '.join(sorted(computed))}.")

        fields |= {field.name for field in self.model.auto_now_fields()}
        if active_resolver.get_local_mro(self.model, fields) or active_resolver.get_model_updates(self.model, fields):
            with transaction.atomic():
                # The update may change which rows this queryset matches.
                rows = self.model._base_manager.filter(pk__in=list(self.values_list("pk", flat=True)))
                old = preupdate_dependent(rows, update_fields=fields)
                count = super().update(**values)
                update_dependent(rows, update_fields=fields, old=old)
        else:
            count = super().update(**values)
        if count:
            rows_written.send(self.model)
        return count

    @transaction.atomic
    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            update_computedfields(obj)
        objs = super().bulk_create(objs, *args, **kwargs)
        if active_resolver.get_model_updates(self.model):
            rows = self.model._base_manager.filter(pk__in=[obj.pk for obj in objs])
            update_dependent(rows, update_local=False)
        if objs:
            rows_written.send(self.model)
        return objs


class UnfilteredManager(models.Manager.from_queryset(BaseQuerySet)):
    """Every record, whoever the current user is. Django saves, deletes and checks links with it."""

    def get_queryset(self):
        return self._queryset_class(self.model, Query(self.model), self._db, self._hints)
