# angee.graphql

The GraphQL API of every app, built with [Strawberry Django](https://strawberry.rocks/docs/django) in the style of [Hasura](https://hasura.io/docs/2.0/queries/postgres/index/).

The exported schema is the only thing a client needs. It says what can be read, changed, filtered and grouped, and how each thing is meant to be shown.

## Where a fact lives

| The fact is | It lives in |
|---|---|
| True wherever the record appears | The Django model |
| About what the API offers | A file in the app's [`schema`](docs/schemas.md) folder |
| Different for each row | A field on the row |
| About what this user may do in general | [`iam`](../iam/README.md) |
| About one page's layout | React |

Each fact is written once. A page in React may override what the schema suggests.

## An example

These excerpts from [Notes](../../examples/notes/schema/console.py) show how a model becomes a GraphQL type.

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

[Other addons can add to it](../base/README.md).

`schema/console.py` says what the API offers in the schema `console`:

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
    name="notes_notes",
    id_column="sqid",
    filterable=["id", "title", "body", "status"],
    sortable=["title", "updated_at"],
    aggregatable=[],
    groupable=["status"],
    insertable=["title", "body"],
    updatable=["title", "body", "version"],
)


@strawberry.type
class Query(notes.query):
    pass


@strawberry.type
class Subscription(notes.query):
    pass
```

The client reads both from the exported schema:

```graphql
"""A note, kept in a folder."""
type NotesNote @resource(name: "notes_notes", model: "notes.Note", icon: "note", title_field: "title", search_fields: ["title", "body"], ordering: ["-updated_at"], latest_by: "updated_at") {
  id: ID!
  folder: NotesFolder
  """Shown in lists and links."""
  title: String!
  body: String! @label(text: "text") @widget(name: "markdown")
  status: NotesNoteStatus!
  word_count: Int!
  version: Int!
  created_at: DateTime!
  updated_at: DateTime!
}

enum NotesNoteStatus {
  """Draft"""
  DRAFT @badge(tone: NEUTRAL)
  """Published"""
  PUBLISHED @badge(tone: SUCCESS)
  """Archived"""
  ARCHIVED @badge(tone: WARNING)
}

type Mutation {
  """Show the note as finished."""
  publish_notes_note(id: ID! @reference(type: "NotesNote"), version: Int!): NotesNote @transition(field: "status", from: ["DRAFT"], to: "PUBLISHED")
}
```

## Read more

| | |
|---|---|
| [Models](docs/models.md) | `Meta` options, fields and choices, and how they appear in the schema |
| [Schemas](docs/schemas.md) | Several schemas, such as one for visitors |
| [Resources](docs/resources.md) | Lists, filters, totals and forms, and how things are named |
| [Mutations](docs/mutations.md) | Changes beyond create, update and delete |
| [Documents with lines](docs/documents.md) | Saving an invoice with its lines, and totals before saving |
| [Changing many records](docs/many-records.md) | One mutation for one record, a selection, or everything that matches |
| [Errors](docs/errors.md) | How a refusal reaches the client |
| [Extending another addon](docs/extensions.md) | Adding fields to a model and API that another addon owns |
| [Records of any kind](docs/records.md) | How ids work, and a proposal for comments, tags and sharing on any model |
| [Permissions](docs/permissions.md) | Who checks them, and which controls to show |
| [Live updates](docs/live-updates.md) | Keeping open pages up to date |
| [Clients](docs/clients.md) | Exporting and reading the schema |
