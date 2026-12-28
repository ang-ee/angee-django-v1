from computedfields.models import ComputedFieldsModel
from django.core import checks
from django_compose.models import Composable

from angee.base.fields import SqidField
from angee.base.models.state import StateMixin
from angee.base.models.time_stamped import TimeStampedMixin
from angee.base.models.user_stamped import UserStampedMixin
from angee.base.querysets import BaseQuerySet


class BaseModel(TimeStampedMixin, UserStampedMixin, StateMixin, ComputedFieldsModel, Composable):
    """The base class of every Angee model. django-compose generates the final model, with what other addons add."""

    sqid = SqidField()

    objects = BaseQuerySet.as_manager()

    class Meta:
        abstract = True
        base_manager_name = "objects"

    @classmethod
    def check(cls, **kwargs):
        return [
            *super().check(**kwargs),
            *(
                checks.Error(
                    f"{manager} does not use BaseQuerySet.",
                    hint="Extend BaseQuerySet, and list BaseModel before plain mixins, to keep bulk writes correct.",
                    obj=cls,
                    id="angee.E001",
                )
                for manager in {*cls._meta.managers, cls._base_manager}
                if not isinstance(manager.get_queryset(), BaseQuerySet)
            ),
        ]
