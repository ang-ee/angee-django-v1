# How permissions work

Each model has a rule that says who may do what. The rule becomes part of the database query, so a user only gets the records they may view, and can only change what the rule allows. This happens in Django's ORM, so it holds for GraphQL, for commands that run on someone's behalf, and for your own Python code.

## Roles, grants and rules

As in [Google Cloud IAM](https://docs.cloud.google.com/iam/docs/overview), a user or a group has a role on a record:

- **A rule** says what gives access to the records of one model: their own fields, their roles, and the records they belong to.
- **A role,** such as `viewer`, is in the rule, which says what it may do. A role can imply others.
- **A grant** gives a role to a user or a group, on one record or on the whole [system](roles.md#the-system).

```
definition notes/note {
    relation created_by: iam/user
    relation folder: notes/folder
    relation viewer: iam/user | iam/group#member
    relation editor: iam/user | iam/group#member

    permission view = change + viewer + folder->view
    permission add = folder->change
    permission change = delete + editor + folder->change
    permission delete = created_by + folder->delete
    permission share = delete
    permission publish = folder->change

    permission change_pinned = folder->change
}
```

In words: you may delete a note if you wrote it, or if you may delete its folder. You may change it if you may delete it, are its editor, or may change its folder. Publishing takes the right to change the folder, so having written the note isn't enough. What isn't written isn't allowed, except to admins of the system and users who have Django's permission for every note.

[Roles and grants](roles.md) and [Rules](rules.md) explain both sides.

### Why `view`, `add`, `change` and `delete`?

They are Django's own words. Django creates these four permissions for every model, such as `notes.change_note`, and uses them in its admin and in `user.has_perm()`. A rule uses the same names, so `has_perm("notes.change_note", note)` asks the rule for `change`.

So it is `view` and not `read`, `add` and not `create`, `change` and not `update` or `write`. For anything else, such as `publish`, choose a name of your own. If a group should have it for every note, also list `publish_note` in the model's `Meta.permissions`, so that Django creates it.

## What is known before the first query

At the start of a request, the middleware reads everything that gives this user access: the rules, their groups, and the roles they have. For each model and permission, that leaves one of three answers:

| Answer | Example | What happens |
|---|---|---|
| All | An admin | No filter |
| None | A visitor who isn't signed in | The database isn't asked |
| Some | Everyone else | The rest of the rule goes into the query |

So `user.has_perm("notes.change_note")`, whether someone may change every note, needs no query.

## Viewing

The filter is part of the query that reads the data. Ann has written some notes, and is a viewer of the notes 3 and 7. When she is the current user, `Note.objects.all()` gives the same notes as this:

```python
Note.unscoped.filter(
    Q(created_by=ann) | Q(pk__in=[3, 7]) | Q(folder__in=Folder.objects.all())  # the folders Ann may view
)
```

When the answer isn't on the record itself, the query also looks at the records it links to: a note's folder, that folder's project, that project's company. A question that several of these links share, such as which companies Ann may view, is written into the query only once.

The same filter applies wherever a table appears in a query: in joins, counts, totals and searches. [Queries](queries.md) has the details.

## Adding, changing and deleting

`save()`, `delete()`, `update()`, `bulk_create()` and `bulk_update()` ask the rule themselves. Nobody has to remember a check:

| To | You need | Asked about the record as |
|---|---|---|
| Add a record | `add` | It was saved |
| Change it | `change` | It was before |
| Delete it | `delete` | It was before |

The question and the change are one transaction. If the answer is no, `PermissionDenied` is raised and nothing is changed.

- **A many-to-many field** belongs to the record that declares it. Adding a tag to a note, or a note to a tag, needs `change` on the note. A `through` model of your own has a rule of its own.
- **What Django deletes or empties along with a record,** because of `on_delete`, isn't asked about. Whoever may delete a folder also deletes the notes in it.
- **A child record on top of a parent that exists,** as in `MarkdownPage(page_ptr=page)`, also needs `change` on that parent.
- **An `update()` can't change an id.** Only `sudo` and admins may.
- **`unscoped` also shows hidden records,** but a change to them is checked all the same. Only `sudo` and admins skip the checks.

### Fields that give access

Some fields decide who may do what: `created_by` and `folder` are both relations in the rule for notes. Whoever may only `change` a note must not get more by changing these. So that takes one of two things:

- `delete` on the record, because then they could also make a new one, or
- everything that the field gives. With `folder->view`, `folder->change` and `folder->delete` in the rule, that is `view`, `change` and `delete`.

If the field leads to a record, they also need `add` for the result. So moving a note to another folder takes the right to add notes there.

If a field has [a permission of its own](#fields), such as `change_folder`, that one counts instead, together with `add`.

## Fields

### Restricting edits to a field

All fields follow `change`, unless the rule has a `change_<field>` permission for that field:

```
permission change_pinned = folder->change
```

Whoever wrote a note may change its title, while only those who may change the folder can pin it. Whoever has `change_pinned` needs no `change` to pin a note. If one field in a `save()` isn't allowed, nothing is saved.

On creation (`add`), someone without `change_<field>` may leave the field untouched so Django fills its default — whether a static `default`, blank/null, a callable default such as `default=dict`, `uuid4`, or `timezone.now` (evaluated once by Django), `db_default`, `auto_now_add`, or a `CurrentUserField` matching the signed-in user. Explicitly supplying the field's static or empty-container default (`dict`/`list`), as forms and GraphQL inputs do, is also allowed; supplying or mutating any other value requires `change_<field>`.

A many-to-many field works the same way, such as `change_tags`.

### Hiding sensitive fields

Keep sensitive columns (such as compensation, bank account numbers, or internal workflow state) on a separate model linked with a `OneToOneField` (keeping `BaseModel`'s own `id`, without `primary_key=True`), protected by its own `view` rule:

```python
class EmployeePay(BaseModel):
    employee = models.OneToOneField("people.Employee", models.CASCADE, related_name="pay")
    hourly_cost = models.DecimalField(max_digits=10, decimal_places=2)
```

```
definition people/employee_pay {
    relation employee: people/employee

    permission view = employee->change
    permission change = employee->change
}
```

How `employee.pay` behaves follows the [same query contract](queries.md#what-isnt-filtered-or-checked) as every other relation:

- **Scoped:** GraphQL queries, filters and mutations (which declare `pay: EmployeePay | None` and load via `select_related`), `EmployeePay.objects`, `Employee.objects.select_related("pay")` (raises `ObjectDoesNotExist` when hidden), `Prefetch("pay", EmployeePay.objects.all())`, and `filter`/`order_by`/`aggregate` through `pay`.
- **Not scoped:** lazy `employee.pay` on an instance loaded without `select_related("pay")`, and plain `prefetch_related("pay")` — Django reads both through `unscoped`. Use `select_related("pay")` or Django's `fetch_mode(FETCH_RAISE)` in Python code that handles untrusted access.

## Methods

`@permission_required` on a model's method asks for the permission of the same name:

```python
from angee.base.permissions import permission_required


@permission_required
@transition(status, source=Status.DRAFT, target=Status.PUBLISHED)
def publish(self):
    """Show the note as finished."""
```

`note.publish()` asks for `publish` on this note, on every call, whether it comes from GraphQL or from Python. For another permission, name it: `@permission_required("change")`. `manage.py check` reports a permission that the rule doesn't have.

Django's decorator of that name is for views. This one is for methods, where the model is already known. It says nothing about whether the method appears in GraphQL.

While it runs, the method may write any field of its own record, also one this user can't change directly. It may also write records that nobody may add or change directly, such as a log. Everything else is checked as usual, and so is another method with `@permission_required` that it calls.

A `@transition` only sets the status, and doesn't save. So the next `save()` of that record may write what the method changed.

## Many records

| | If one isn't allowed |
|---|---|
| `Note.objects.filter(...).update(...)`, `.delete()`, `.bulk_create()` | Nothing is changed |
| A method called for a selection in the UI | The others go through, and each record gets its own answer |

An `update()` or `delete()` only reaches the records this user may view.

## Sharing

Sharing a record gives a user or a group a role on it. Giving or taking one needs the record's `share` permission. See [who may give a role](roles.md#who-may-give-a-role).

## When something changes

A change to a rule, role, group or grant applies from the next query, also later in the same request. [The current user](current-user.md#the-middleware) says when access is read again.

## Code that nobody asked for

A nightly job has no user behind it. It says so, and is then not checked:

```python
with sudo():
    Note.objects.filter(status="archived").delete()
```

A job that somebody started runs as that user, with `user_context(user)`. Code that says neither gets an error. See [The current user](current-user.md).

## Without `iam`

Models don't know about permissions. `iam` adds the checks by extending `BaseModel`, and without it everything works, unchecked.
