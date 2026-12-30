# angee.iam

Users, roles, and who may do what. Each app writes its rules next to its models, and every query leaves out what the current user may not view. A user is a person or an agent: the same rules hold for both.

## An example

The model is an ordinary one, and knows nothing about permissions:

```python
class Note(BaseModel):
    folder = models.ForeignKey("notes.Folder", models.CASCADE, null=True, related_name="notes")
    title = models.CharField(max_length=200)
```

`permissions.zed`, in the same app, says who may do what:

```
definition notes/note {
    relation created_by: auth/user
    relation folder: notes/folder
    relation viewer: auth/user | auth/group#member

    permission change = created_by + folder->change
    permission view = change + viewer + folder->view
}
```

A note may be viewed by whoever may change it, by the users and groups it is shared with, and by everyone who may view its folder.

Ordinary Django code then follows the rules:

```python
Note.objects.all()                                  # the notes this user may view
Note.objects.select_related("folder")               # a folder they may not view is None
Folder.objects.annotate(note_count=Count("notes"))  # counts only the notes they may view
user.has_perm("notes.change_note", note)
```

## The words

| Word | Means | Lives in |
|---|---|---|
| Permission | Something one may do: Django's `view`, `add`, `change` and `delete`, or a name of your own | The rule |
| Relation | How a user, a group or another record is linked to this one, such as `created_by` or `viewer` | The rule |
| [Rule](docs/rules.md) | The relations and permissions of one model | `permissions.zed`, then the `Rule` table |
| [Grant](docs/roles.md#sharing-one-record) | One user or group holds a relation on one record | The `Grant` table |
| [Role](docs/roles.md) | Permissions for every record of a model. The role `admin` may do everything | The `Role` table |

## The language

The rules use a small part of [Zed](https://authzed.com/docs/spicedb/concepts/schema), the language of SpiceDB. There is no SpiceDB server: the rules become part of Django's own SQL. In SpiceDB's words, a rule is a definition and a grant is a relationship.

| | |
|---|---|
| Same as in Zed | `definition`, `relation`, `permission`, `+`, `&`, `->`, `nil`, `auth/group#member` |
| Left out | `-`, `.any()`, `.all()`, caveats, expiry, and everyone as `user:*`. A permission may only depend on itself down a [tree](docs/rules.md#trees) |
| Our own | The comment after a relation, which says [where it comes from](docs/rules.md#relations), and `any` for a `GenericForeignKey` |

Whoever knows Zed can read these rules. But SpiceDB ignores comments, and with them our conditions, so the same file could give more access there.

## Not there yet

- **Changes aren't checked.** Whoever may view a record can also change and delete it, so this isn't ready for real data. Only `has_perm` answers for `add`, `change` and `delete`, and for `add` only once the record is saved.
- **Rules** can't yet have permissions for single fields.
- **Django's password reset** finds no user, because an anonymous visitor may not view any.

## Read more

| | |
|---|---|
| [How permissions work](docs/permissions.md) | The whole of it on one page |
| [Rules](docs/rules.md) | Writing `permissions.zed`, and editing rules in a running project |
| [Users, roles and sharing](docs/roles.md) | The first admin, roles, groups, and sharing one record |
| [Queries](docs/queries.md) | What is filtered, what isn't, why someone can't see a record, and the way [from the rule to the SQL](docs/queries.md#from-the-rule-to-the-sql) |
| [The current user](docs/current-user.md) | On whose behalf code runs, also in commands and background work |
