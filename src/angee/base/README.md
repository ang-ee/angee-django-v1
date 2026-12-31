# angee.base

The models, fields and querysets that every Angee addon builds on.

## Declaring a model

```python
# notes/models.py
class Note(VersionedMixin, BaseModel):
    folder = models.ForeignKey("notes.Folder", models.CASCADE, related_name="notes")
    title = models.CharField(max_length=200)

    class Meta:
        ordering = ["-updated_at"]
```

This is an ordinary Django model, and any other addon can add to it. As in Django, `abstract = True` makes a mixin instead, without a table.

`class Meta` has three more options, `title_field`, `search_fields` and `icon`, explained in [Models](../graphql/docs/models.md#class-meta-the-whole-model).

## One model from several addons

Another addon adds a field from its own folder, and `notes` doesn't know about it:

```python
# ratings/models.py
class NoteRating(BaseModel, extends="notes.Note"):
    rating = models.PositiveSmallIntegerField(default=0)
```

`manage.py compose` puts the parts together and writes the final model to the project's `runtime` folder:

```
notes/models.py      Note          what the owner wrote
ratings/models.py    NoteRating    what another addon adds
        ↓  manage.py compose
runtime/notes/models.py            the final model, with one table
```

`runtime` is generated. Never edit it or import from it.

## Using a model

Import it from the addon that owns it, as in any Django project:

```python
from notes.models import Note

Note.objects.filter(rating=5)
```

With [`iam`](../iam/README.md) installed, `objects` leaves out what the current user may not view. It does so by extending `BaseModel` with a `query_class`. `Note.unscoped` isn't scoped to the user, and has every note.

This is the final model, with the fields of every addon. [django-compose](https://github.com/ang-ee/django-compose) puts it in place of the declaration once all models are loaded, before any app's `ready()`.

**The exception is `models.py`,** and every module it imports. They are loaded before the final models exist, so there:

| To | Write |
|---|---|
| Link to a model | `models.ForeignKey("notes.Folder", ...)` |
| Use a model of another app in a method | `from notes import models as notes` at the top, and `notes.Note` in the method |
| Connect a signal | `@receiver(post_save, sender="notes.Note")` |

`from notes.models import Note` would keep the declaration there, without `objects` and the fields of other addons.

## Stored computed fields

A field declared with `computedfields.models.computed` has one value for everyone. `BaseModel` runs every stored computation unscoped (`sudo()`) and ignores relation and prefetch caches loaded by the caller, restoring those caches afterwards so hidden records never leak onto the caller's instance:

```python
@computed(models.IntegerField(default=0), depends=[("items", ["amount"])], default_on_create=True)
def total(self) -> int:
    return self.items.aggregate(total=models.Sum("amount", default=0))["total"]
```

So `self.company` and `self.items` produce the same stored value regardless of who loaded the instance or which `select_related` / `prefetch_related` caches were attached. Avoid relying on custom `Prefetch(..., to_attr=...)` attributes inside a computed method.

For a total of what the current user can see, use a queryset annotation. Calculated fields work only on the default database.

## Rules

- **Call the parent with `super().save()`,** never `super(Note, self).save()`: `Note` is the final model by then, so it would call itself.
- **Extend with `BaseModel`,** and list `BaseModel` before plain mixins. Otherwise bulk writes would skip calculated fields; `manage.py check` refuses it.
- **In a data migration,** `update()` leaves `updated_at` alone and calculated fields are not recalculated. Set `updated_at` yourself if the change should show, and run `manage.py updatedata` afterwards.
- **An addon that extends another requires it** in its `pyproject.toml`.
- **Run `manage.py compose`** after changing a model, before `makemigrations`.

[Extending another addon](../graphql/docs/extensions.md) shows how the added fields reach the API.

## When Django changes

Check `BaseQuerySet` against Django's `update()` and `delete()`, which also set `_for_write` and clear `_result_cache`.
