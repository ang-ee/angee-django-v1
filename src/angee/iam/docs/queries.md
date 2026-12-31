# Queries

Every queryset of a `BaseModel` leaves out what the [current user](current-user.md) may not view, wherever the model appears in the query:

| Query | What the user gets |
|---|---|
| `Note.objects.all()` | The notes they may view |
| `.select_related("folder")` | `None` for a folder they may not view |
| `.filter(folder__name="Salaries")` | Nothing, if they may not view that folder. Its name can't be guessed this way |
| `.exclude(remark="…")` | Keeps the records whose `remark` they can't see, like those where it is empty |
| `Folder.objects.annotate(n=Count("notes"))` | Counts only the notes they may view |
| `Task.objects.annotate(n=Count("tags"))` | Counts only the tags they may view, also through a many-to-many link. With a `through` model of your own, its rule decides |
| `folder.notes.all()`, `.prefetch_related("notes")` | The notes they may view |
| `.aggregate()`, `Exists()`, subqueries, unions | The same |
| `.update()`, `.delete()` | Reach only the records they may view, and need `change` or `delete` on [each of them](permissions.md#adding-changing-and-deleting) |
| `.filter(remark="…")`, `.order_by("remark")`, `.values("remark")` | Take the field as empty, where they [can't see it](permissions.md#fields) |

Admins get everything, with no condition added.

The filter is worked out when the query runs, not when it is written. A queryset made for one user and run for another gives what the second may view.

**A child model** (`inherits=`) needs a rule of its own. If `MarkdownPage` is a child of `Page`, `MarkdownPage.objects` follows only the rule of `MarkdownPage`, also for the fields it has from `Page`. `Page.objects` follows the rule of `Page`.

## `objects` and `unscoped`

`objects` is scoped to the current user: it leaves out what they may not view. `Note.unscoped` isn't, and gives every note. Django itself uses it to save, to delete and to check links, because hidden records are still there. Use it for work that must see everything, never to show something to a user. Changes made with it are checked as usual. For a whole block of code, use [`sudo`](current-user.md) instead.

A manager of your own is filtered too, as long as its queryset extends `BaseQuerySet`.

On PostgreSQL, `select_for_update()` can't lock a record that a link might not find, and here any link might not. So with `select_related`, lock only the records themselves: `select_for_update(of=("self",))`.

## What isn't filtered or checked

- **`note.folder`, when it is loaded only then.** Django reads it with `unscoped`. Load it in the query with `select_related`, or ask `has_perm`. `prefetch_related("folder")` does the same; write `Prefetch("folder", Folder.objects.all())`. GraphQL already loads links through `objects`.
- **`note.folder_id`.** The id of a hidden folder shows, though nothing else about it does.
- **Models that don't extend `BaseModel`,** such as Django's own `auth.Group`. Use `iam.Group` and `iam.Permission`, which are filtered.
- **Raw SQL.**
- **The table behind a many-to-many field,** when you write to it directly, as in `Note.tags.through.objects.create(…)`. Use `note.tags.add(…)`, which is checked.
- **`@computed` fields.** They store [one value for everyone](../../base/README.md#stored-computed-fields), calculated from all records.
- **Uniqueness.** A duplicate of a hidden record is refused, which does tell that it exists.

**Removing many-to-many links** touches only what the user may view. `project.members.set([ann])` and `project.members.clear()` keep the members they can't see, without an error.

**A required link** may lead to a hidden record too. The row stays, also when you sort by a field of that record. In Python, `line.invoice` then raises Django's `Invoice.DoesNotExist`. In GraphQL, write its type as `Invoice | None`, or the whole answer fails.

## Why can't Ann see this note?

```python
with sudo():
    note = Note.objects.select_related("folder").get(pk=7)  # does it exist?
    print(ann.is_active)  # a disabled account sees nothing
    print(ZedDefinition.objects.get(name="notes/note").as_zed())  # the table counts, not the file
    print(ann.get_all_grants())  # her roles, also through her groups

ann.has_perm("notes.view_folder", note.folder)  # ask the same of each link

with user_context(ann):
    print(Note.objects.filter(pk=note.pk).query)  # the parts of the rule that apply to Ann
```

A part of the rule, such as `viewer` or `folder->view`, that is missing from the SQL doesn't apply to her: she has no such role or group. If no part applies, printing the query raises Django's `EmptyResultSet`: Django knows that nothing can match, so there is no SQL to show. If the file is right and the table isn't, run `migrate`. If somebody edited the rule, [go back to the app's version](rules.md#editing-a-rule).

## From the rule to the SQL

This section is for those who work on `iam` itself. It follows one query by Ann, who has written some notes and folders, and has no roles:

```python
Note.objects.select_related("folder")
```

These are the rules, without their relations:

```
definition notes/folder {
    permission change = created_by + editor
    permission view = change + viewer
}

definition notes/note {
    permission change = created_by + folder->change
    permission view = change + viewer + folder->view
}
```

### 1. The rules and Ann's access are read

The rules are in [two tables](rules.md#rules-in-the-database). `load_rules` in `management.py` copies them there from every app's `permissions.zed` at the end of each `migrate`, as Django does with its own permissions. `zed.py` reads the files, with the parser [Lark](https://lark-parser.readthedocs.io). No request needs it: `ZedDefinition.unscoped.policy()` makes the objects in `policy.py` from the tables.

When Ann's request starts, the middleware in `base` makes her the current user. The one in `iam` then calls `access_of(ann)`. Once per request, that reads the rules, her groups, and her roles with all those they include, into an `Access` object.

### 2. The rule becomes a `Q`

`Access.condition(Note, "view")` looks at everything that `view` adds up, and keeps what can apply to Ann:

| In the rule | For Ann |
|---|---|
| `created_by` | `Q(created_by__in=[ann])` |
| `folder->view` | `Q(folder__in=...)`, with the folders she may view |
| `folder->change` | Left out: whoever may change a folder may also view it, so the line above covers it |
| `viewer` | Left out: she isn't a viewer of any note |

What is left is joined with "or". The folders she may view come from the folder's own rule, in the same way. For her, that is `Q(created_by__in=[ann])`.

If nothing is left, as for an anonymous visitor, the database isn't asked at all. For an admin, there is no condition.

`user.has_perm("notes.view_note", note)` uses the same `Q`.

### 3. The `Q` goes into the query

`Note.objects` uses our own subclass of Django's `Query`, `PermissionQuery`. It has a condition for each table, which looks up the current user when Django writes the SQL:

- **Notes,** the table that the query starts from: in the `WHERE`, by `Viewable`.
- **Folders,** a joined table: in the `ON` of the join, by `PermissionJoin`. So a note whose folder she may not view stays, with `folder = None`.

A manager's `get_queryset` couldn't do this. It filters only the table that a query starts from, and Django joins the others without asking their managers.

### 4. The SQL

```sql
WITH records0_view_folder AS (                             -- the folders Ann may view
    SELECT id AS pk FROM notes_folder WHERE created_by_id IN (1)
)
SELECT ... FROM notes_note
LEFT OUTER JOIN notes_folder
    ON notes_note.folder_id = notes_folder.id
    AND (notes_folder.created_by_id IN (1))                -- hides a folder she may not view
WHERE notes_note.created_by_id IN (1)                      -- her own notes
   OR notes_note.folder_id IN (SELECT * FROM records0_view_folder)  -- notes in those folders
```

`WITH` gives a subquery a name, so that it can be used several times. If tasks and projects in the same query also led to folders, all of them would use `records0_view_folder`, and the folder's rule would still be written only once. `SharedSubquery` in `cte.py` does this. We don't use the django-cte library for it, because there you attach each `WITH` before the query is written. We only find out which ones a query needs while Django writes it. The library may support that one day: see its [issue 154](https://github.com/dimagi/django-cte/issues/154).

### When Django changes

These parts of Django aren't documented, so check this addon with every new version:

| | Used to |
|---|---|
| `Query.join_class`, `where` and `alias_map`, `Join` | Add the conditions |
| `Query.build_filter` and `is_nullable` | Keep the records whose link or field is hidden |
| `Query.get_compiler`, `SQLCompiler.compile` and `Col` | Write the `WITH` and mask fields the user can't see |
| `Query.resolve_ref`, `Col.identity` and `Col.relabeled_clone` | Keep field rules on `OuterRef` and match selected columns in unions |
| `Query._gen_cols` | Find the fields an expression reads, including references to the outer query |
| `SQLCompiler.get_default_columns` and `get_select_from_parent` | Select inherited fields separately when parent and child need their own values |
| `Model.save_base` | Ask the rule for every way to save one record |
| `QuerySet(model, query)` and `select_for_update(of=…)` | Ask the rules about stored records, and lock them |
| `QuerySet._not_support_combined_queries` and `_fields` | Refuse the bulk writes that Django refuses |
| `Query.clear_where`, `reset_refcounts` and `add_filter` | Update only the records that were asked about, and keep the annotations |
| `connection.run_on_commit` and `atomic_blocks` | Notice a rollback, also of a savepoint, after a change to access |
