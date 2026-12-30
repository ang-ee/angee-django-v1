# Queries

Every queryset of a `BaseModel` leaves out what the [current user](current-user.md) may not view, wherever the model appears in the query:

| Query | What the user gets |
|---|---|
| `Note.objects.all()` | The notes they may view |
| `.select_related("folder")` | `None` for a folder they may not view |
| `.filter(folder__name="Salaries")` | Nothing, if they may not view that folder. Its name can't be guessed this way |
| `Folder.objects.annotate(n=Count("notes"))` | Counts only the notes they may view |
| `Task.objects.annotate(n=Count("tags"))` | Counts only the tags they may view, also through a many-to-many link. With a `through` model of your own, its rule decides |
| `folder.notes.all()`, `.prefetch_related("notes")` | The notes they may view |
| `.aggregate()`, `Exists()`, subqueries, unions | The same |
| `.update()`, `.delete()` | Reach only the records they may view. Whether they may change them [isn't checked yet](../README.md#not-there-yet) |

Admins get everything, with no condition added.

The filter is worked out when the query runs, not when it is written. A queryset made for one user and run for another gives what the second may view.

**A child model** (`inherits=`) needs a rule of its own. If `MarkdownPage` is a child of `Page`, `MarkdownPage.objects` follows only the rule of `MarkdownPage`, also for the fields it has from `Page`. `Page.objects` follows the rule of `Page`.

## `objects` and `unscoped`

`objects` is scoped to the current user: it leaves out what they may not view. `Note.unscoped` isn't, and gives every note. Django itself uses it to save, to delete and to check links, because hidden records are still there. Use it for work that must see everything, never to show something to a user. For a whole block of code, use [`sudo`](current-user.md) instead.

A manager of your own is filtered too, as long as its queryset extends `BaseQuerySet`.

## What isn't filtered

- **`note.folder`, when it is loaded only then.** Django reads it with `unscoped`. Load it in the query with `select_related`, or ask `has_perm`. `prefetch_related("folder")` does the same; write `Prefetch("folder", Folder.objects.all())`. GraphQL already loads links through `objects`.
- **`note.folder_id`.** The id of a hidden folder shows, though nothing else about it does.
- **Django's own models,** such as `Group`, and others that don't extend `BaseModel`.
- **Raw SQL.**
- **`@computed` fields.** Their value is stored once for everyone, so it is always calculated from all records.
- **Uniqueness.** A duplicate of a hidden record is refused, which does tell that it exists.

**Removing many-to-many links** touches only what the user may view. `project.members.set([ann])` and `project.members.clear()` keep the members they can't see, without an error.

**A required link** may lead to a hidden record too. The row stays, also when you sort by a field of that record. In Python, `line.invoice` then raises Django's `Invoice.DoesNotExist`. In GraphQL, write its type as `Invoice | None`, or the whole answer fails.

## Why can't Ann see this note?

```python
with sudo():
    note = Note.objects.select_related("folder").get(pk=7)     # does it exist?
    print(ann.is_active)                                       # a disabled account sees nothing
    print(Rule.objects.get(type="notes/note").text)            # the table counts, not the file
    print(Grant.objects.filter(user=ann))                      # shared with her. Look at her groups too

ann.has_perm("notes.view_folder", note.folder)                 # ask the same of each link

with user_context(ann):
    print(Note.objects.filter(pk=note.pk).query)               # the parts of the rule that apply to Ann
```

A part of the rule, such as `viewer` or `folder->view`, that is missing from the SQL doesn't apply to her: she has no such grant, group or role. If no part applies, printing the query raises Django's `EmptyResultSet`: Django knows that nothing can match, so there is no SQL to show. If the file is right and the table isn't, run `migrate`. If somebody edited the rule, set `rule.text = rule.shipped_text` and save it.

## From the rule to the SQL

This section is for those who work on `iam` itself. It follows one query by Ann, who has written some notes and folders, and with whom nothing is shared:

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

The rules are in the `Rule` table. `load_rules` in `management.py` copies them there from every app's `permissions.zed` at the end of each `migrate`, as Django does with its own permissions.

When Ann's request starts, the middleware in `base` makes her the current user. The one in `iam` then calls `access_of(ann)`. Once per request, that reads the rules, and her groups, roles, permissions and grants, into an `Access` object.

### 2. The rule becomes a `Q`

`Access.condition(Note, "view")` looks at everything that `view` adds up, and keeps what can apply to Ann:

| In the rule | For Ann |
|---|---|
| `created_by` | `Q(created_by__in=[ann])` |
| `folder->view` | `Q(folder__in=...)`, with the folders she may view |
| `folder->change` | Left out: whoever may change a folder may also view it, so the line above covers it |
| `viewer` | Left out: nothing is shared with her |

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
| `Query.join_class`, `where` and `alias_map` | Add the conditions |
| `Query.get_compiler` | Write the `WITH` |
| `connection.run_on_commit` and `atomic_blocks` | Notice that a change to someone's access was rolled back |
