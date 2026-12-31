from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, nullcontext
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
from angee.base.models.stamped import StampedQuerySet
from angee.base.models.state import StateMixin
from angee.base.models.time_stamped import TimeStampedMixin
from angee.base.models.user_stamped import UserStampedMixin
from angee.base.signals import rows_written

TITLES = ("title", "name", "label", "display_name")


# A computed value is the same for everyone, so it is calculated from all records, whoever saves.
active_resolver._compute = sudo(active_resolver._compute)  # type: ignore[method-assign]
active_resolver._bulk_updater = sudo(active_resolver._bulk_updater)  # type: ignore[method-assign]


class WriteQuerySet[M: models.Model](models.QuerySet[M]):
    """Check and report bulk writes, including those on Django's own models exposed through proxies."""

    def update(self, **values: Any) -> int:
        self._for_write = True
        fields = {self.model._meta.get_field(name).name for name in values}
        with self.model.checked("change", self, self.db, values) as ids:
            rows = self
            if ids is not None:
                # An UpdateQuery would run the original filters again without the field masks.
                # Keep annotations for assignments such as update(title=F("new_title")).
                rows = self.all()
                rows.query.clear_where()
                rows.query.reset_refcounts({})
                rows.query.add_filter("pk__in", ids)
            count = rows._update_rows(fields, values, ids)
            if count:
                rows_written.send(self.model, using=self.db)
        self._result_cache = None  # Django cleared the cache on the checked queryset, which can be a clone.
        return count

    def _update_rows(self, fields: set[str], values: dict[str, Any], ids: list[Any] | None) -> int:
        return super().update(**values)

    def delete(self) -> tuple[int, dict[str, int]]:
        self._for_write = True
        with self.model.checked("delete", self, self.db) as ids:
            # Applying the filters again during a cascade could change which rows match.
            rows = self if ids is None else self.model._base_manager.using(self.db).filter(pk__in=ids)
            result = super(WriteQuerySet, rows).delete()
        self._result_cache = None
        return result

    delete.alters_data = True  # type: ignore[attr-defined]
    delete.queryset_only = True  # type: ignore[attr-defined]  # As in Django: `Note.objects.delete()` doesn't exist.

    def bulk_create(
        self,
        objs: Iterable[M],
        batch_size: int | None = None,
        ignore_conflicts: bool = False,
        update_conflicts: bool = False,
        update_fields: Collection[str] | None = None,
        unique_fields: Collection[str] | None = None,
    ) -> list[M]:
        if ignore_conflicts or update_conflicts:
            raise TypeError("Conflict options would make it unclear which records to check.")
        self._for_write = True
        objs = list(objs)
        with transaction.atomic(self.db), self.model.checked("add", objs, self.db):
            created = self._bulk_create(objs, batch_size)
            if created:
                rows_written.send(self.model, using=self.db)
            return created

    def _bulk_create(self, objs: list[M], batch_size: int | None) -> list[M]:
        """Extend this to include dependent changes in the same checked write."""
        return super().bulk_create(objs, batch_size)


class BaseQuerySet[M: BaseModel](StampedQuerySet[M], WriteQuerySet[M]):
    """Also keep computed fields correct when many rows are written at once."""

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

    def _update_rows(self, fields: set[str], values: dict[str, Any], ids: list[Any] | None) -> int:
        if computed := fields & set(active_resolver.get_computedfields(self.model)):
            raise FieldError(f"Computed fields cannot be updated: {', '.join(sorted(computed))}.")
        if not (
            active_resolver.get_local_mro(self.model, fields) or active_resolver.get_model_updates(self.model, fields)
        ):
            return super()._update_rows(fields, values, ids)

        if self.db != DEFAULT_DB_ALIAS:
            raise NotSupportedError("django-computedfields would write the new values to the default database.")
        with transaction.atomic(self.db):
            # The update may change which rows this queryset matches.
            if ids is None:
                ids = list(self.order_by().values_list("pk", flat=True))
            rows = self.model._base_manager.using(self.db).filter(pk__in=ids)
            old = preupdate_dependent(rows, update_fields=fields)
            count = super()._update_rows(fields, values, ids)
            update_dependent(rows, update_fields=fields, old=old)
            return count

    def _bulk_create(self, objs: list[M], batch_size: int | None) -> list[M]:
        for obj in objs:
            update_computedfields(obj)
        objs = super()._bulk_create(objs, batch_size)
        if active_resolver.get_model_updates(self.model):
            rows = self.model._base_manager.using(self.db).filter(pk__in=[obj.pk for obj in objs])
            update_dependent(rows, update_local=False)
        return objs


BaseManager = models.Manager.from_queryset(BaseQuerySet)


class UnscopedManager[M: BaseModel](BaseManager[M]):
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
        return model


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
    ) -> AbstractContextManager[list[Any] | None]:
        """Limit the write to the ids selected by `iam`, if it needed to check them."""
        return nullcontext()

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
                    id="angee.E001",
                )
                for manager in managers
                if not isinstance(manager.get_queryset(), BaseQuerySet)
            ),
        ]

    @classmethod
    def _check_options(cls) -> Iterator[checks.CheckMessage]:
        title, search = cls._meta.title_field, cls._meta.search_fields or []
        if title and not hasattr(cls, title):
            yield checks.Error(f"title_field refers to '{title}', which doesn't exist.", obj=cls, id="angee.E002")
        try:
            cls._base_manager.values(*search)
        except FieldError as error:
            yield checks.Error(f"search_fields: {error}", obj=cls, id="angee.E003")
