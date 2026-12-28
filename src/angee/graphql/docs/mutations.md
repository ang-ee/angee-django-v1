# Mutations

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
    def publish_notes_note(self, info: Info, id: NoteID, version: int) -> Note | None:
        return change(info, id, version, models.Note.publish)
```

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
