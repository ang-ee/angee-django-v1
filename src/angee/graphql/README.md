# angee.graphql

One GraphQL API from the `schema.py` of every app, built with [Strawberry Django](https://strawberry.rocks/docs/django) in the style of [Hasura](https://hasura.io/docs/2.0/queries/postgres/index/).

The exported schema is the only thing a client needs. It says what can be read, changed, filtered and grouped, and how each thing is meant to be shown.

## Where a fact lives

| The fact is | It lives in |
|---|---|
| True wherever the record appears | The Django model |
| About what the API offers | `schema.py` |
| Different for each row | A field on the row |
| About what this person may do in general | `iam` |
| About one page's layout | React |

Each fact is written once. A page in React may override what the schema suggests.

## The model

```python
class Note(VersionedMixin, BaseModel):
    """A note, kept in a folder."""

    class Status(StateChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", Tone.SUCCESS, "Published"

    title = models.CharField(max_length=200, help_text="Shown in lists and links.")
    body = MarkdownField("text", blank=True)
    status = StateField(choices_enum=Status, default=Status.DRAFT)

    class Meta:
        ordering = ["-updated_at"]
        icon = "note"
        title_field = "title"
        search_fields = ["title", "body"]
```

## The schema

```python
@model_type(models.Note)
class Note:
    id: auto
    title: auto
    body: auto
    status: auto
    version: auto


notes = hasura_resource(
    Note,
    model=models.Note,
    name="notes",
    id_column="sqid",
    filterable=["id", "title", "body", "status"],
    sortable=["title", "updated_at"],
    aggregatable=[],
    groupable=["status"],
    insertable=["title", "body"],
    updatable=["title", "body", "version"],
    live=True,
)
```

`model_type` is `strawberry_django.type` that also copies the model's facts. The lists in `hasura_resource` decide what clients may do. A field that isn't listed can't be used that way.

### Mutations

Create, update and delete are generated. Anything else is a method on the model and a short mutation that calls it:

```python
def change(info, id, version, transition):
    rows = notes.row_by_id(info, id)
    note = rows.get()
    note.version = version
    transition(note)
    note.save()
    return optimize(rows.all(), info).first()


@strawberry.type
class Mutation(notes.mutation):
    @strawberry.mutation(description=getdoc(models.Note.publish), directives=[transition(models.Note.publish)])
    def publish_note(self, info: Info, id: NoteID, version: int) -> Note | None:
        return change(info, id, version, models.Note.publish)
```

`NoteID` is `Annotated[strawberry.ID, strawberry.argument(directives=[Reference(type="Note")])]`. The method holds the rules and knows nothing about GraphQL. When it changes the status, it is a `django-fsm` transition, and `transition()` copies its statuses into the schema. The client can then show the button only where the status allows it.

### Permissions

This addon knows nothing about permissions. Django's ORM applies them, so every queryset already holds only what this person may see, and a refused change raises `PermissionDenied`.

Besides the record's status, the client needs two things to show the right controls:

- **This person's general rights,** such as creating notes, come from `iam` in one query, with a subscription for changes.
- **Whether a record is read-only** for them is `read_only` on the record, an ordinary field that the queryset annotates.

Both only decide what is displayed. The ORM checks every change again.

### Live updates

`live=True` adds a subscription that tells open pages which records changed:

```graphql
subscription {
  notes_changed {
    changes { id change note { title status } }
  }
}
```

- **`change`** is `CREATED`, `UPDATED` or `DELETED`, and is sent once the save is final.
- **`note`** is optional. It is read for each person, so the ORM applies their permissions, with only the fields the page asks for. It is `null` when the note is deleted or this person may no longer see it, so the page removes the row.
- **Only ids travel between servers,** never the contents.
- **A bulk change is one message** with all its ids. `update()`, `bulk_update()` and `bulk_create()` announce their changes too.
- **A page updates an edited row in place.** It loads its list again, at most once a second, when rows may have been added or moved, or totals may have changed.
- **Nobody receives the id** of a record they could never see.

Messages travel through Django Channels.

## The result

```graphql
"""A note, kept in a folder."""
type Note @live @resource(name: "notes", model: "notes.Note", icon: "note", title_field: "title", search_fields: ["title", "body"], ordering: ["-updated_at"]) {
  id: ID!
  """Shown in lists and links."""
  title: String!
  body: String! @label(text: "text") @widget(name: "markdown")
  status: NoteStatus!
  version: Int!
}

enum NoteStatus {
  """Draft"""
  DRAFT @badge(tone: NEUTRAL)
  """Published"""
  PUBLISHED @badge(tone: SUCCESS)
}

type Mutation {
  """Show the note as finished."""
  publish_note(id: ID! @reference(type: "Note"), version: Int!): Note @transition(field: "status", from: ["DRAFT"], to: "PUBLISHED")
}
```

## What to declare where

### `class Meta`: facts about the whole model

| Option | Says | When you leave it out |
|---|---|---|
| `title_field` | What names a record in links, pickers and headings. May be a calculated field or property | `title`, `name`, `label` or `display_name`, whichever comes first |
| `search_fields` | What the search box looks in. May reach a linked record: `folder__name` | The title |
| `icon` | The usual icon for a record. A page may use another | A generic icon |
| `ordering` | The default order | Django's rule |
| `verbose_name`, `verbose_name_plural` | What people call it | Django's rule |
| `get_latest_by` | The date behind "recent" | `updated_at` |

The first three are ours, added by `BaseModel`; the others are Django's. Ours never appear in migrations, and `manage.py check` refuses a field or property that doesn't exist. A child model inherits its parent's options and `ordering`, and may set its own.

They reach the client in `@resource` on the type, with the name of the resource. `ordering` includes only fields that `schema.py` lists as sortable, and `search_fields` must be filterable.

**A fact belongs in `Meta` only if** it is about the whole model, true wherever the record appears, read by something that works for every model, and not already said by a field, a mixin or Django. So these are not `Meta` options: a status field, start and end dates, columns, an image, an owner, permissions.

### Fields: facts about one value

| Declare | In the schema |
|---|---|
| `verbose_name` | `@label`, used for columns, forms and filters. Without one, the field's name in words |
| `help_text` | The description |
| `TextField`, `DateField`, `BooleanField` and so on | The GraphQL type, which decides the usual editor |
| `ColorField`, `MarkdownField` | `@widget` |
| `MoneyField(currency_field="order.currency")` | `@money` |
| `QuantityField(unit_field="unit")`, `PercentField` | `@unit`, `@percent` |
| `SecretField` | `@secret` on the input. It is never on the type; a `has_…` field says whether it is set |
| `create_only=True` | `@create_only` |
| `ForeignKey` | The linked type, never a bare id. In forms and filters, `@reference` names the type |
| `ForeignKey("self")` named `parent` | The type's own `parent` field, which makes it a tree |
| `PositionField(scope="project")` | `@position`: the order people drag records into |

### Choices: facts about one state

| Declare | In the schema |
|---|---|
| `TextChoices` | An enum, with the labels as descriptions |
| `StateChoices` with a `Tone` | `@badge` on the enum value |

### Mixins and addons: what a record can do

| Declare | In the schema |
|---|---|
| The archive or trash mixin | `@archivable`, `@trashable` |
| The addon for history or sharing | `@history`, `@shareable` |

### `schema.py`: what the API offers

| Declare | In the schema |
|---|---|
| `hasura_resource` | `notes`, `notes_by_pk`, `insert_notes_one`, `update_notes_by_pk`, `delete_notes_by_pk` |
| `filterable`, `sortable` | `notes_bool_exp`, `notes_order_by` |
| `aggregatable`, `groupable` | `notes_aggregate`, `notes_groups` |
| `insertable`, `updatable`, or `writable` for both | `notes_insert_input`, `notes_set_input`; required fields end in `!` |
| `filterable_aliases`, `sortable_aliases` | The same, for calculated values such as "overdue" |
| `live=True` | The `notes_changed` subscription, and `@live` on the type |
| A list inside a record | `limit`, `where` and `order_by`, as on the main list |
| An id argument | `@reference`: the type it points to. The first one is the record the mutation works on |
| `transition(Note.publish)` on a mutation | `@transition`: the statuses it works from, and the one it leads to |
| `Destructive()` on a mutation | `@destructive`: hard to undo, so the client asks first |

### The row: what differs per record

Whether it is read-only for this person, and anything people choose themselves, such as a tag's color.

### React: how a page looks

Columns, layout, menus, and which field a board, calendar or status bar uses.

## Conventions

- **Names** are snake_case, as in Django. A resource is plural (`notes`), its type is singular (`Note`), and an enum is the model plus the choices class (`NoteStatus`).
- **Ids:** `id` is always the public `sqid`. A linked record is filtered with `folder__sqid`. The database key is never shown.
- **Enums** use member names (`DRAFT`) everywhere, also in filters.
- **Groups** use the filter's name in capitals, so `STATUS` filters on `status`.
- **Mutations** are named verb first: `publish_note`. They return the record they changed or created, or `null` when this person may no longer see it. When the answer isn't a record, such as a connection test, they return a small type of their own.
- **Results** may always be `null`, so one refused mutation doesn't empty the answers of the others.
- **`version`** is sent with every change to a versioned record. An outdated one is refused.
- **Links** to a record's page come from Django's `get_absolute_url`.

## Errors

A refusal is a GraphQL error with a code. Raise Django's own exception:

| Raise | Code |
|---|---|
| `ValidationError` | `VALIDATION`, with `validationErrors` for each field and `formErrors`. Each has a `message` and Django's `code` |
| `PermissionDenied` | `PERMISSION_DENIED` |
| `ObjectDoesNotExist` | `NOT_FOUND` |
| `ConcurrentUpdate` | `STALE_REVISION` |
| `TransitionNotAllowed` | `BAD_USER_INPUT` |
| `ProtectedError`, `RestrictedError` | `BAD_USER_INPUT`: other records still use this one |
| Anything else | `INTERNAL`: logged, and its details hidden from the client |

A method that refuses says why: `raise ValidationError("Add a title first.", code="no_title")`. `TransitionNotAllowed` only says that the status doesn't allow it.

## How the client gets it

```sh
manage.py export_schema angee.graphql.schema --path schema.graphql
```

The React build reads this file and generates typed queries, lists, filters and forms from it. MCP reads the same schema in Python.

Read the exported file, not introspection: GraphQL introspection leaves out where directives are used.

## Adding a fact

1. Use ordinary GraphQL if it can say it: a type, an enum, a description.
2. Otherwise declare it on the model, as a `Meta` option or a field class.
3. Add its directive to `directives.py` and copy it in `model_type`.
4. A type without a model, or a calculated field, takes the same directive by hand: `strawberry_django.field(directives=[Widget(name="markdown")])`.
