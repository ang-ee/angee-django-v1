from computedfields.models import ComputedFieldsModel
from django.core import checks
from django.core.exceptions import FieldError
from django.db.models.base import ModelBase
from django.db.models.sql import Query
from django_compose.models import Composable

from angee.base.fields import SqidField
from angee.base.models.state import StateMixin
from angee.base.models.time_stamped import TimeStampedMixin
from angee.base.models.user_stamped import UserStampedMixin
from angee.base.querysets import BaseQuerySet, UnfilteredManager

OPTIONS = ("title_field", "search_fields", "icon")
TITLES = ("title", "name", "label", "display_name")


class BaseModelMetaclass(ModelBase):
    """Make every model extendable by other addons, and add our options to `class Meta`.

    A model is a declaration from which django-compose generates the final one, unless its `Meta` says `abstract`
    (a mixin, as in Django) or `proxy`.
    """

    def __new__(cls, name, bases, attrs, **kwargs):
        # As in Django, a model without a `Meta` uses its parent's.
        inherited_meta = next((base.Meta for base in bases if hasattr(base, "Meta")), object)
        meta = attrs.setdefault("Meta", type("Meta", (inherited_meta,), {}))
        declared = {option: vars(meta)[option] for option in OPTIONS if option in vars(meta)}
        for option in declared:
            delattr(meta, option)
        if not {"abstract", "proxy"} & set(vars(meta)):
            meta.abstract = True
            if not {"concrete", "extends", "inherits"} & set(kwargs):
                kwargs["concrete"] = True
        model = super().__new__(cls, name, bases, attrs, **kwargs)

        for option in OPTIONS:
            inherited = (getattr(base._meta, option, None) for base in model.__mro__[1:] if hasattr(base, "_meta"))
            setattr(model._meta, option, declared.get(option) or next(filter(None, inherited), None))
        if "extends" not in kwargs:  # Another addon's field must not change what names a record.
            model._meta.title_field = model._meta.title_field or next((n for n in TITLES if hasattr(model, n)), None)
        model._meta.get_latest_by = model._meta.get_latest_by or "updated_at"
        model._meta.base_manager_name = "unfiltered"  # Not in `Meta`, where a mixin listed first would replace it.
        return model


class BaseModel(
    TimeStampedMixin, UserStampedMixin, StateMixin, ComputedFieldsModel, Composable, metaclass=BaseModelMetaclass
):
    """The base class of every Angee model."""

    sqid = SqidField()

    objects = BaseQuerySet.as_manager()
    unfiltered = UnfilteredManager()
    query_class = Query  # What `objects` starts from. `iam` replaces it, to leave out what someone may not view.

    class Meta:
        abstract = True

    def save(self, *, update_fields=None, **kwargs):
        # django-computedfields would save the whole row when `update_fields` is empty.
        if update_fields is None or (update_fields := set(update_fields)):
            super().save(update_fields=update_fields, **kwargs)

    @classmethod
    def check(cls, **kwargs):
        return [
            *super().check(**kwargs),
            *cls._check_options(),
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

    @classmethod
    def _check_options(cls):
        title, search = cls._meta.title_field, cls._meta.search_fields or []
        if title and not hasattr(cls, title):
            yield checks.Error(f"title_field refers to '{title}', which doesn't exist.", obj=cls, id="angee.E002")
        try:
            cls._base_manager.values(*search)
        except FieldError as error:
            yield checks.Error(f"search_fields: {error}", obj=cls, id="angee.E003")
