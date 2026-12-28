# Extending another addon

An addon can add to a model and its API from its own folder. The addon that owns the model doesn't know about it, and without the extra addon nothing of it remains.

## The model

[django-compose](https://github.com/ang-ee/django-compose/blob/main/docs/models.md) adds the fields to the owner's table:

```python
# ratings/models.py
class NoteRating(BaseModel, extends="notes.Note"):
    rating = models.PositiveSmallIntegerField(default=0)
```

[One model from several addons](../../base/README.md#one-model-from-several-addons) explains how the parts become one model.

## The API

```python
# ratings/schema/console.py
from angee.graphql.types import model_type
from notes.models import Note
from notes.schema.console import notes


@model_type(Note, extend=True)
class NoteRating(Rateable):
    rating: auto


notes.extend(filterable=["rating"], sortable=["rating"], groupable=["rating"], writable=["rating"])

types = [NoteRating]
```

| Declare | Adds |
|---|---|
| `model_type(Note, extend=True)` | Fields, [interfaces](records.md) and directives to the note's type |
| `strawberry.input(..., extend=True)` | Fields to the input of a handwritten mutation |
| `notes.extend(...)` | Fields to the filters, sorting, groups and forms of a [resource](resources.md), or to its lines: `lines={"lines": ["discount"]}` |
| `types` | The classes above, for the schema to pick up. A forgotten one is refused |

The client sees one type, as if the owner had declared it all:

```graphql
type NotesNote implements Rateable { id: ID!  title: String!  rating: Int! … }
```

## Rules

- **An addon only adds.** A field the type already has is refused when the schema is built.
- **Extend in the file of the same schema,** which is loaded before the schema is built. Later is too late.
- **Dependencies go one way:** the addon that extends requires the owner, never the reverse.
