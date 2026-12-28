# Mutations

Create, update and delete are generated. Anything else is a method on the model, and one line in `schema.py`:

```python
@strawberry.type
class Mutation(notes.mutation):
    publish_notes_note = method_mutation(notes, models.Note.publish)
```

The mutation loads the note, calls the method, saves, and reads the note again for the client. If anything fails, nothing is saved.

The method holds the rules and knows nothing about GraphQL. The mutation takes from it:

| In the schema | Comes from |
|---|---|
| Description | The method's docstring |
| `id` with `@reference`, the type it points to | The resource. The first id is the record the mutation works on |
| `version` | Asked for when the model has `VersionedMixin` |
| `@transition`: the statuses it works from, and the one it leads to | The method's `django-fsm` transition. The client can show the button only where the status allows it |

When it is hard to undo, add `directives=[Destructive()]`, so the client asks first.

## With more arguments

Write the mutation out when the method needs more than the record:

```python
NoteID = Annotated[strawberry.ID, strawberry.argument(directives=[Reference(type="NotesNote")])]


@strawberry.type
class Mutation(notes.mutation):
    @strawberry.mutation(description=getdoc(models.Note.remind), directives=[transition(models.Note.remind)])
    def remind_notes_note(self, info: Info, id: NoteID, version: int, on: date) -> Note | None:
        return notes.change(info, id, lambda note: note.remind(on), version=version)
```

`transition()` is only for a method that changes the status.

Write an ordinary function, not `async def`. Each query and mutation runs whole in one thread, also under ASGI, because a database transaction can't span several. Only subscriptions are async.

## Conventions

- **Names** start with the verb, then the app and model: `publish_notes_note`.
- **The result** is the record that was changed or created, or `null` when this person may no longer see it. When the answer isn't a record, such as a connection test, it is a small type of its own.
- **Results may always be `null`,** so one refused mutation doesn't empty the answers of the others.
- **`version`** is required with every change to a versioned record, and in its update form. An outdated one is refused.
- **A refusal** is an [error](errors.md), never a result.
- **`@preview`** on any mutation shows what it [would do](documents.md#totals-before-saving), without doing it.

## Before a delete

A delete can take other records with it. Every resource says which, for one record, a selection or everything that matches a filter, and deletes nothing:

```graphql
{ notes_folders_delete_preview(where: {id: {_eq: "notes_folder_UkLWZg9D"}}) {
  deletes { model count }
  blocked { model count }
} }
```

`blocked` counts the records that still use one of these, so Django would refuse the delete, and then `deletes` is empty. `model` is the one in `@resource`, such as `notes.Note`. Both come from Django's own `Collector`, which also does the real delete.

## After a change

The answer to every mutation names the resources it changed, and the client reloads what it shows of them:

```json
{"data": {...}, "extensions": {"changed": ["notes_folders", "notes_notes"]}}
```

There is nothing to declare. It covers everything the mutation wrote, also in other addons, and values calculated from it: a new note changes `notes_folders`, because a folder shows `note_count`.

- **Calculate a value from other records with `@computed` or `annotate`,** never in a plain property. That is how the server knows what it depends on. Write `annotate` as an expression, not as a function of `info`, which can't be read in advance.
- **Write many rows with a queryset of a `BaseModel`,** such as `update()` or `bulk_create()`. Django itself doesn't report those writes. `bulk_create()` refuses `ignore_conflicts` and `update_conflicts`, and `update()` refuses `version`.
- **Leave Django's `ATOMIC_REQUESTS` off.** With it, nothing is saved yet when the answer is written, so `changed` is empty. Every mutation has its own transaction already.
- **Only names are sent.** The change may include records this person can't see.
- **Other people** hear about it through [live updates](live-updates.md).
