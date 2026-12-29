# How permissions work

Each model has a rule that says who may do what. The rule becomes part of the database query, so a person only gets the records they may view, and can only change what the rule allows. This happens in Django's ORM, so it holds for GraphQL, for commands that run on someone's behalf, and for your own Python code.

## The rule

```
definition notes/note {
    relation created_by: auth/user
    relation folder: notes/folder
    relation viewer: auth/user | auth/group#member
    relation unfiled: auth/group#member // the members group where folder = null

    permission view = change + viewer + folder->view
    permission add = folder->view + unfiled
    permission change = created_by + folder->change
    permission delete = created_by + folder->delete
    permission publish = folder->change

    // fields: pinned
    permission pin = folder->change
}
```

In words: you may change a note if you wrote it, or if you may change its folder. Publishing takes the right to change the folder, so having written the note isn't enough. What isn't written isn't allowed, except to admins and people whose role covers the model.

[Rules](rules.md) explains how to write one.

## What is known before the first query

At the start of a request, the middleware reads everything that gives this person access: the rules, and their groups, roles, permissions and grants. For each model and permission, that leaves one of three answers:

| Answer | Example | What happens |
|---|---|---|
| All | An admin | No filter |
| None | A visitor who isn't signed in | The database isn't asked |
| Some | Everyone else | The rest of the rule goes into the query |

So `user.has_perm("notes.change_note")`, whether someone may change every note, needs no query.

## Viewing

The filter is part of the query that reads the data. Ann has written some notes, and the notes 3 and 7 are shared with her:

```sql
SELECT ... FROM notes_note
WHERE id IN (3, 7) OR created_by_id IN (1)
   OR folder_id IN (...the folders Ann may view...)
```

When the answer isn't on the record itself, the query also looks at the records it links to: a note's folder, that folder's project, that project's company. A question that several of these links share, such as which companies Ann may view, is written into the query only once.

The same filter applies wherever a table appears in a query: in joins, counts, totals and searches. [Queries](queries.md) has the details.

Viewing works today. Everything from here up to and including "Sharing" is how it will work, and isn't checked yet.

## Adding, changing and deleting

`save()`, `delete()`, `update()` and `bulk_create()` ask the rule themselves. Nobody has to remember a check:

| To | You need |
|---|---|
| Add a record | `add`, asked about the new record as it was saved |
| Change it | `change` |
| Delete it | `delete` |
| Move it, for example to another folder | `delete` where it was, and `add` where it goes |

The question and the change are one transaction. If the answer is no, `PermissionDenied` is raised and nothing is changed.

## Fields

`// fields: pinned` means that `pinned` can only be changed by those with the permission below it, here `pin`. All other fields follow `change`. If one field in a `save()` isn't allowed, nothing is saved.

## Methods

A method that people can call is marked with `@action`, and needs the permission of the same name:

```python
@action
@transition(status, source=Status.DRAFT, target=Status.PUBLISHED)
def publish(self):
    """Show the note as finished."""
```

`note.publish()` asks for `publish`. If the rule has no permission of that name, it asks for `change`. It asks on every call, whether it comes from GraphQL or from Python.

While it runs, the method may write any field of its own record, also one this person can't change directly. It may also write records that nobody may add or change directly, such as a log. Everything else is checked as usual, and so is another action that it calls.

## Many records

| | If one isn't allowed |
|---|---|
| `Note.objects.filter(...).update(...)`, `.delete()`, `.bulk_create()` | Nothing is changed |
| An action on a selection in the UI | The others go through, and each record gets its own answer |

An `update()` or `delete()` only reaches the records this person may view.

## Sharing

A grant gives a person or a group a relation on one record, such as `viewer`. Giving or removing one needs the record's `share` permission, and you can't give more than you have yourself. Whoever may `share` a record can also change its owner. See [Users, roles and sharing](roles.md).

## When something changes

A change to a rule, role, group or grant applies from the next query, also later in the same request. [The current user](current-user.md#the-middleware) says when access is read again.

## Code that nobody asked for

A nightly job has no person behind it. It says so, and is then not checked:

```python
with override(None):
    Note.objects.filter(status="archived").delete()
```

A job that somebody started runs as that person, with `override(user)`. Code that says neither gets an error. See [The current user](current-user.md).

## Without `iam`

Models don't know about permissions. `iam` adds the checks by extending `BaseModel`, and without it everything works, unchecked.
