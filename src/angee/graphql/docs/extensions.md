# Extending another addon

An addon can add to a model and its API from its own folder. The addon that owns the model doesn't know about it, and without the extra addon nothing of it remains.

## The model

[django-compose](https://github.com/ang-ee/django-compose/blob/main/docs/models.md) adds the fields to the owner's table:

```python
# ratings/models.py
class NoteRating(BaseModel, extends="notes.Note"):
    rating = models.PositiveSmallIntegerField(default=0)

    class Meta:
        abstract = True
```

Every model can be extended. Its class is declared with `concrete=True` and `abstract = True`, and django-compose generates the final model from it and its extensions. So elsewhere, use the final model:

| In | Write |
|---|---|
| A link | `models.ForeignKey("notes.Folder", ...)` |
| Other code | `apps.get_model("notes.Note")` |
| The addon's own `schema.py` | `models = apps.get_app_config("notes").models_module`, then `models.Note` |

## The API

```python
# ratings/schema.py
from notes.schema import notes


@strawberry_django.type(apps.get_model("notes.Note"), name="NotesNote", extend=True)
class NoteRating(Rateable):
    rating: auto


notes.extend(filterable=["rating"], sortable=["rating"], groupable=["rating"], writable=["rating"])

types = [NoteRating]
```

| Declare | Adds |
|---|---|
| `strawberry_django.type(..., extend=True)` | Fields, [interfaces](records.md) and directives to the type with that name |
| `strawberry.input(..., extend=True)` | Fields to the input of a handwritten mutation |
| `notes.extend(...)` | Fields to the filters, sorting, groups and forms of a [resource](resources.md) |
| `types` | The classes above, for the schema to pick up |

The client sees one type, as if the owner had declared it all:

```graphql
type NotesNote implements Rateable { id: ID!  title: String!  rating: Int! … }
```

## Rules

- **An addon only adds.** A field the type already has is refused when the schema is built.
- **Extend in `schema.py`,** which is loaded before the schema is built. Later is too late.
- **Dependencies go one way:** the addon that extends requires the owner, never the reverse.
