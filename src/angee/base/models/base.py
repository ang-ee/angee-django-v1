from computedfields.models import ComputedFieldsModel
from django.core import checks

from angee.base.models.public_id import PublicIdMixin
from angee.base.models.state import StateMixin
from angee.base.models.time_stamped import TimeStampedMixin
from angee.base.models.user_stamped import UserStampedMixin
from angee.base.querysets import BaseQuerySet


class BaseModel(PublicIdMixin, TimeStampedMixin, UserStampedMixin, StateMixin, ComputedFieldsModel):
    """The base class of every Angee model."""

    objects = BaseQuerySet.as_manager()

    class Meta:
        abstract = True
        base_manager_name = "objects"  # Related managers, such as `folder.notes`, write through it.

    @classmethod
    def check(cls, **kwargs):
        return [
            *super().check(**kwargs),
            *(
                checks.Error(
                    f"{manager} does not use BaseQuerySet.",
                    hint="Extend BaseQuerySet, or stamped and computed fields go stale on update().",
                    obj=cls,
                    id="angee.E001",
                )
                for manager in cls._meta.managers
                if not isinstance(manager.get_queryset(), BaseQuerySet)
            ),
        ]
