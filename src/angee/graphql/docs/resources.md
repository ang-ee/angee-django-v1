# Resources

`hasura_resource` offers a model to clients. Its lists decide what they may do: a field that isn't listed can't be used that way. What a page looks like, such as its columns, layout and menus, is decided in React.

| Declare | In the schema |
|---|---|
| `hasura_resource` | `notes_notes`, `notes_notes_by_pk`, `insert_notes_notes_one`, `update_notes_notes_by_pk`, `delete_notes_notes_by_pk` |
| `filterable`, `sortable` | `notes_notes_bool_exp`, `notes_notes_order_by` |
| `aggregatable`, `groupable` | `notes_notes_aggregate`, `notes_notes_groups` |
| `insertable`, `updatable`, or `writable` for both | `notes_notes_insert_input`, `notes_notes_set_input`; required fields end in `!` |
| `lines` | The [lines of a document](documents.md) in its forms, saved with it |
| `filterable_aliases`, `sortable_aliases` | The same, for calculated values such as "overdue" |
| `class Subscription(notes.query)` | The same queries, [live](live-updates.md) |
| Deleting is allowed | `notes_notes_delete_preview`: [what a delete takes with it](mutations.md#before-a-delete) |
| A list inside a record | `limit`, `where` and `order_by`, as on the main list |

## Names

Every name starts with its app, so two apps can both have a `Folder`:

| | For `notes.Folder` |
|---|---|
| Type | `NotesFolder` |
| Resource, in the plural | `notes_folders` |
| Enum: the model plus the choices class | `NotesFolderStatus` |
| Mutation: the verb first | `archive_notes_folder` |
| Id | `notes_folder_UkLWZg9D` |

- Fields, arguments and operations are snake_case, as in Django.
- `id: auto` is the `sqid` of a `BaseModel`. For another model, name the field that clients may see: `id: strawberry.ID = strawberry_django.field(field_name="uuid")`.
- An interface is shared by many apps, so it has no app in its name: `Commentable`.
- Enums use member names (`DRAFT`) everywhere, also in filters.
- A group has its filter's name in capitals, so `STATUS` filters on `status`.

## Linked records

List a linked record's fields as Django paths: `filterable=["folder__sqid", "folder__name"]`. The client filters by them as fields of that record, with its public id as `id`:

```graphql
{ notes_notes(where: {folder: {id: {_eq: "notes_folder_UkLWZg9D"}}}) { title } }
```

An id that doesn't exist matches nothing. In a group, the linked id is `folder_id`, and `FOLDER_ID` in `group_by`.

## Groups

`having` filters groups by their totals, and looks like the `aggregate` it filters:

```graphql
{ notes_notes_groups(group_by: [{field: STATUS}], having: {count: {_gt: 5}, sum: {word_count: {_gt: 1000}}}) {
  key { status }
  aggregate { count sum { word_count } }
} }
```
