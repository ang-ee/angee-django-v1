from computedfields.models import active_resolver, preupdate_dependent, update_computedfields, update_dependent
from django.core.exceptions import FieldError
from django.db import transaction

from angee.base.querysets.stamped import StampedQuerySet
from angee.base.signals import rows_written


class BaseQuerySet(StampedQuerySet):
    """Also keep computed fields correct when many rows are written at once."""

    def update(self, **values):
        fields = {self.model._meta.get_field(name).name for name in values}
        if computed := fields & set(active_resolver.get_computedfields(self.model)):
            raise FieldError(f"Computed fields cannot be updated: {', '.join(sorted(computed))}.")

        fields |= {field.name for field in self.model.update_stamps()}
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

    update.alters_data = True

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
