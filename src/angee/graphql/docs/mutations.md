# Mutations

Create, update and delete are generated. Anything else is a method on the model and a short mutation that calls it:

```python
@strawberry.type
class Mutation(notes.mutation):
    @strawberry.mutation(description=getdoc(models.Note.publish), directives=[transition(models.Note.publish)])
    def publish_notes_note(self, info: Info, id: NoteID, version: int) -> Note | None:
        return notes.change(info, id, models.Note.publish, version=version)
```

`notes.change` loads the note, sets the `version`, calls the method, saves, and reads the note again for the client. If anything fails, nothing is saved.

The method holds the rules and knows nothing about GraphQL. When it changes the status, it is a `django-fsm` transition, and `transition()` copies its statuses into the schema. The client can then show the button only where the status allows it.

| Declare | In the schema |
|---|---|
| An id argument | `@reference`: the type it points to. The first one is the record the mutation works on |
| `transition(Note.publish)` on a mutation | `@transition`: the statuses it works from, and the one it leads to |
| `Destructive()` on a mutation | `@destructive`: hard to undo, so the client asks first |

An id argument is written once and reused:

```python
NoteID = Annotated[strawberry.ID, strawberry.argument(directives=[Reference(type="NotesNote")])]
```

## Conventions

- **Names** start with the verb, then the app and model: `publish_notes_note`.
- **The result** is the record that was changed or created, or `null` when this person may no longer see it. When the answer isn't a record, such as a connection test, it is a small type of its own.
- **Results may always be `null`,** so one refused mutation doesn't empty the answers of the others.
- **`version`** is sent with every change to a versioned record. An outdated one is refused.
- **A refusal** is an [error](errors.md), never a result.
- **`@preview`** on any mutation shows what it [would do](documents.md#totals-before-saving), without doing it.

## Before a delete

A delete can take other records with it. Every resource says which, for one record, a selection or everything that matches a filter, and deletes nothing:

```graphql
{ notes_folders_delete_preview(where: {id: {_eq: "notes_folder_UkLWZg9D"}}) {
  deletes { type count }
  blocked { type count }
} }
```

`blocked` counts the records that still use one of these, so Django would refuse the delete. Both come from Django's own `Collector`, which also does the real delete.

## After a change

The answer to every mutation names the resources it changed, and the client reloads what it shows of them:

```json
{"data": {...}, "extensions": {"changed": ["notes_folders", "notes_notes"]}}
```

There is nothing to declare. It covers everything the mutation wrote, also in other addons, and values calculated from it: a new note changes `notes_folders`, because a folder shows `note_count`.

- **Calculate a value from other records with `@computed` or `annotate`,** never in a plain property. That is how the server knows what it depends on.
- **Only names are sent.** The change may include records this person can't see.
- **Other people** hear about it through [live updates](live-updates.md).
