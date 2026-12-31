from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, nullcontext
from functools import wraps
from typing import Any, ClassVar, Self, cast

from computedfields.models import (
    ComputedFieldsModel,
    preupdate_dependent,
    update_computedfields,
    update_dependent,
)
from computedfields.resolver import active_resolver
from django.core import checks
from django.core.exceptions import FieldError
from django.db import DEFAULT_DB_ALIAS, NotSupportedError, models, transaction
from django.db.models.base import ModelBase
from django.db.models.options import Options
from django.db.models.sql import Query
from django_compose.models import Composable

from angee.base.current_user import sudo
from angee.base.fields import SqidField
from angee.base.models.stamped import StampedQuerySet, auto_now_fields
from angee.base.models.state import StateMixin
from angee.base.models.time_stamped import TimeStampedMixin
from angee.base.models.user_stamped import UserStampedMixin
from angee.base.signals import rows_written

TITLES = ("title", "name", "label", "display_name")


class BaseQuerySet[M: models.Model](StampedQuerySet[M]):
    """Check, stamp and report what is written to many rows at once, and keep computed fields correct."""

    def __init__(
        self,
        model: type[M] | None = None,
        query: Query | None = None,
        using: str | None = None,
        hints: dict[str, Any] | None = None,
    ) -> None:
        if query is None and model is not None:  # Django copies a queryset without one.
            query = model.query_class(model)
        super().__init__(model, query, using, hints)

    def update(self, **values: Any) -> int:
        self._for_write = True
        fields = {self.model._meta.get_field(name).name for name in values}
        if computed := fields & set(active_resolver.get_computedfields(self.model)):
            raise FieldError(f"Computed fields cannot be updated: {', '.join(sorted(computed))}.")
        with self.model.checked("change", self, self.db, values) as rows:
            count: int = rows._update_rows(fields, values)
            if count:
                rows_written.send(self.model, using=self.db)
        self._result_cache = None  # Django cleared the cache of `rows`, which can be another queryset.
        return count

    def _update_rows(self, fields: set[str], values: dict[str, Any]) -> int:
        fields |= {field.name for field in auto_now_fields(self.model)}
        if not (
            active_resolver.get_local_mro(self.model, fields) or active_resolver.get_model_updates(self.model, fields)
        ):
            return super().update(**values)
        if self.db != DEFAULT_DB_ALIAS:
            raise NotSupportedError("django-computedfields would write the new values to the default database.")
        with transaction.atomic(self.db):
            # The update may change which rows this queryset matches.
            ids = list(self.order_by().values_list("pk", flat=True))
            rows = self.model._base_manager.using(self.db).filter(pk__in=ids)
            with sudo():
                old = preupdate_dependent(rows, update_fields=fields)
            count = super().update(**values)
            with sudo():
                update_dependent(rows, update_fields=fields, old=old)
            return count

    def delete(self) -> tuple[int, dict[str, int]]:
        self._for_write = True
        with self.model.checked("delete", self, self.db) as rows:
            result = super(BaseQuerySet, rows).delete()
        self._result_cache = None
        return result

    delete.alters_data = True  # type: ignore[attr-defined]
    delete.queryset_only = True  # type: ignore[attr-defined]  # As in Django: `Note.objects.delete()` doesn't exist.

    def bulk_create(self, objs: Iterable[M], *args: Any, **kwargs: Any) -> list[M]:
        self._for_write = True
        objs = list(objs)
        with transaction.atomic(self.db), self.model.checked("add", objs, self.db):
            created = self._bulk_create(objs, *args, **kwargs)
            if created:
                rows_written.send(self.model, using=self.db)
            return created

    def _bulk_create(self, objs: list[M], *args: Any, **kwargs: Any) -> list[M]:
        """Do the work. Extend this instead of `bulk_create` if the rules need what you add."""
        for obj in objs:
            update_computedfields(obj)
        objs = super().bulk_create(objs, *args, **kwargs)
        if active_resolver.get_model_updates(self.model):
            if self.db != DEFAULT_DB_ALIAS:
                raise NotSupportedError("django-computedfields would write the new values to the default database.")
            rows = self.model._base_manager.using(self.db).filter(pk__in=[obj.pk for obj in objs])
            with sudo():
                update_dependent(rows, update_local=False)
        return objs


BaseManager = models.Manager.from_queryset(BaseQuerySet)


class UnscopedManager[M: models.Model](BaseManager[M]):
    """Every record, whoever the current user is. Django saves, deletes and checks links with it."""

    def get_queryset(self) -> BaseQuerySet[M]:
        rows: BaseQuerySet[M] = self._queryset_class(self.model, Query(self.model), self._db, self._hints)  # type: ignore[attr-defined]
        return rows


class BaseOptions(Options):
    """What `class Meta` accepts besides Django's options."""

    title_field: str | None
    search_fields: Sequence[str] | None
    icon: str | None


OPTIONS = tuple(BaseOptions.__annotations__)


class BaseModelMetaclass(ModelBase):
    """Make every model extendable by other addons, and add our options to `class Meta`.

    A model is a declaration from which django-compose generates the final one, unless its `Meta` says `abstract`
    (a mixin, as in Django) or `proxy`.
    """

    def __new__(cls, name: str, bases: tuple[type, ...], attrs: dict[str, Any], **kwargs: Any) -> ModelBase:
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
        model = cast("type[BaseModel]", super().__new__(cls, name, bases, attrs, **kwargs))

        for option in OPTIONS:
            inherited = (getattr(base._meta, option, None) for base in model.__mro__[1:] if hasattr(base, "_meta"))
            setattr(model._meta, option, declared.get(option) or next(filter(None, inherited), None))
        if "extends" not in kwargs:  # Another addon's field must not change what names a record.
            model._meta.title_field = model._meta.title_field or next((n for n in TITLES if hasattr(model, n)), None)
        model._meta.get_latest_by = model._meta.get_latest_by or "updated_at"
        # Otherwise Django takes the first manager that a model declares, which could be its own `unscoped`.
        model._meta.default_manager_name = model._meta.default_manager_name or "objects"
        model._meta.base_manager_name = "unscoped"  # Not in `Meta`, where a mixin listed first would replace it.
        for field in model._meta.local_fields:
            if (computed := getattr(field, "_computed", None)) and not getattr(computed["func"], "_unscoped", False):
                computed["func"] = unscoped_compute(computed["func"])
        return model


def unscoped_compute(func: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Run a stored computed field unscoped and without caller-loaded relation caches."""

    @wraps(func)
    def compute(instance: models.Model) -> Any:
        fields_cache = instance._state.fields_cache
        prefetched = getattr(instance, "_prefetched_objects_cache", None)
        # Keep unsaved related objects in memory; clear DB-backed or hidden-None relation caches.
        instance._state.fields_cache = {
            name: obj for name, obj in fields_cache.items() if isinstance(obj, models.Model) and obj.pk is None
        }
        if prefetched is not None:
            instance._prefetched_objects_cache = {}
        try:
            with sudo():
                return func(instance)
        finally:
            instance._state.fields_cache = fields_cache
            if prefetched is not None:
                instance._prefetched_objects_cache = prefetched

    compute._unscoped = True  # type: ignore[attr-defined]
    return compute


class BaseModel(
    TimeStampedMixin, UserStampedMixin, StateMixin, ComputedFieldsModel, Composable, metaclass=BaseModelMetaclass
):
    """The base class of every Angee model."""

    _meta: ClassVar[BaseOptions]

    sqid = SqidField()

    objects = BaseManager()  # type: ignore[assignment]
    unscoped = UnscopedManager()
    query_class = Query  # What `objects` starts from. `iam` replaces it, to leave out what someone may not view.

    class Meta:
        abstract = True

    @classmethod
    def checked(
        cls, permission: str, records: Iterable[models.Model], using: str, values: dict[str, Any] | None = None
    ) -> AbstractContextManager[Any]:
        """Surround a write of many records, and yield those to write. `iam` asks the rules here."""
        return nullcontext(records)

    def checked_call(self, permission: str) -> AbstractContextManager[None]:
        """Surround a method with `@permission_required`. `iam` replaces this too."""
        return nullcontext()

    # The same as in Django. Only django-computedfields still accepts these without their names.
    def save(self, *, update_fields: Iterable[str] | None = None, **kwargs: Any) -> None:  # type: ignore[override]
        # django-computedfields would save the whole row when `update_fields` is empty.
        if update_fields is None or (update_fields := set(update_fields)):
            super().save(update_fields=update_fields, **kwargs)

    @classmethod
    def check(cls, **kwargs: Any) -> list[checks.CheckMessage]:
        managers: set[models.Manager[Self]] = {*cls._meta.managers, cls._base_manager}
        return [
            *super().check(**kwargs),
            *cls._check_options(),
            *(
                checks.Error(
                    f"{manager} does not use BaseQuerySet.",
                    hint="Extend BaseQuerySet, and list BaseModel before plain mixins, to keep bulk writes correct.",
                    obj=cls,
                    id="base.E001",
                )
                for manager in managers
                if not isinstance(manager.get_queryset(), BaseQuerySet)
            ),
        ]

    @classmethod
    def _check_options(cls) -> Iterator[checks.CheckMessage]:
        title, search = cls._meta.title_field, cls._meta.search_fields or []
        if title and not hasattr(cls, title):
            yield checks.Error(f"title_field refers to '{title}', which doesn't exist.", obj=cls, id="base.E002")
        try:
            cls._base_manager.values(*search)
        except FieldError as error:
            yield checks.Error(f"search_fields: {error}", obj=cls, id="base.E003")
