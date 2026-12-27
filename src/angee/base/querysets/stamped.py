from django.db import models


class StampedQuerySet(models.QuerySet):
    """Stamp the rows changed by `update()` and `bulk_update()`."""

    def update(self, **values):
        row = self.model()
        stamps = {field.name: field.pre_save(row, add=False) for field in self.model.update_stamps()}
        return super().update(**stamps | values)

    update.alters_data = True
