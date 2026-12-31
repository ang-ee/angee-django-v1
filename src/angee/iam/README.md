# angee.iam

Users, roles, and who may do what. Roles are given as in [Google Cloud IAM](https://docs.cloud.google.com/iam/docs/overview): a user or a group has a role on a record. Each model's rule decides what the role allows. Queries then leave out what the current user may not view, and a change that isn't allowed raises `PermissionDenied`. A user is a person or an agent: the same rules hold for both.

## An example

The model is an ordinary one, and knows nothing about permissions:

```python
class Note(BaseModel):
    folder = models.ForeignKey("notes.Folder", models.CASCADE, null=True, related_name="notes")
    title = models.CharField(max_length=200)
```

**The rule** says what gives access to a note. It is in `permissions.zed`, in the same app:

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
}
```

`created_by` and `folder` are fields of the note. `viewer` and `editor` are **roles**: they can be given to users and groups. So a note may be viewed by whoever may change it, by its viewers, and by everyone who may view its folder.

**A grant** gives a role to someone:

```python
viewer = Role.objects.get(name="notes/note#viewer")

note.grants.create(role=viewer, user=ann)  # this note
Grant.objects.create(role=viewer, group=support)  # on the system: every note
```

Ordinary Django code then follows the rules:

```python
Note.objects.all()  # the notes this user may view
Note.objects.select_related("folder")  # a folder they may not view is None
Folder.objects.annotate(note_count=Count("notes"))  # counts only the notes they may view
user.has_perm("notes.change_note", note)

note.save()  # PermissionDenied, if they may not change it
```

To try it, run `manage.py seed_notes` in a project with the [notes example](../../examples/notes/permissions.zed). It adds the users admin, alice and bob, with folders and notes that they share.

## The words

| Word | Means | In Google Cloud |
|---|---|---|
| Permission | Something one may do: Django's `view`, `add`, `change` and `delete`, or a name of your own | Permission |
| [Role](docs/roles.md) | What someone may do, such as `viewer`. The rule says which permissions it gives. A role can [imply others](docs/roles.md#roles-that-imply-others) | Role |
| [Grant](docs/roles.md#grants) | A user or a group has a role on one record, or on the system | Role binding |
| [System](docs/roles.md#the-system) | What is above every record. An admin of the system may do everything | Organization |
| [Rule](docs/rules.md) | What gives access to the records of one model: their fields, their roles, and the records they belong to | Fixed: from organization to folder to project |

A rule, with its roles, comes with the app, and an admin can edit it. Whoever may `share` a record gives the roles on it.

## The language

The rules are written in [Zed](https://authzed.com/docs/spicedb/concepts/schema), the language of SpiceDB. There is no SpiceDB server: the rules become part of Django's own SQL.

| | |
|---|---|
| Used | `definition`, `relation`, `permission`, `caveat`, `+`, `&`, `->`, `nil`, `self`, `iam/group#member`, `iam/user:*` |
| Left out | `-`, `.any()`, `.all()` and expiry. A permission may only depend on itself down a [tree](docs/rules.md#trees) |
| Our own meaning | A relation is [the model field of its name](docs/rules.md#relations), or a role. A role that names a system role is included in it. `any` stands for a record of any type |

A comment is just a comment.

## Not there yet

- **In GraphQL,** a client can't ask what a user may do, and has no mutations for grants, roles and rules.
- **Grants** don't expire, and have no conditions, such as a time or an IP address.
- **Django's password reset** finds no user, because an anonymous visitor may not view any.

## Read more

| | |
|---|---|
| [How permissions work](docs/permissions.md) | The whole of it on one page |
| [Roles and grants](docs/roles.md) | The first admin, roles, groups, and sharing a record |
| [Rules](docs/rules.md) | Writing `permissions.zed`, and editing rules in a running project |
| [Queries](docs/queries.md) | What is filtered, what isn't, why someone can't see a record, and the way [from the rule to the SQL](docs/queries.md#from-the-rule-to-the-sql) |
| [The current user](docs/current-user.md) | On whose behalf code runs, also in commands and background work |
