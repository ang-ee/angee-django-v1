# Users, roles and sharing

There are two ways to give access that isn't already in a record's fields:

| | Covers | Example |
|---|---|---|
| A role | Every record of a model | Support may view all notes |
| A grant | One record | Ann may view this note |

Only admins see and change either, unless you write [rules](rules.md) for `iam/role` and `iam/grant`.

## The first admin

```sh
manage.py createsuperuser
```

This gives the new user the role `admin`, which may do everything, in every app. There is no separate superuser column: `user.is_superuser` says whether they hold that role, directly or through a group. An admin makes another by adding them to it.

## Who sees whom

Users may view only their own record. So `select_related("created_by")` gives `None` for the author of somebody else's note. To show users to each other, give a role the permission `iam.view_user`, or edit the rule `auth/user` in the table.

## Roles

A role holds Django's own permissions, and has users and groups:

```python
support = Role.objects.create(name="support")
support.permissions.add(Permission.objects.get(content_type__app_label="notes", codename="view_note"))
support.groups.add(helpdesk)
```

`user.has_perm("notes.view_note")`, without a record, says whether someone has a permission for all of them. A permission given directly to a user or group, as in any Django project, counts just the same.

`ann.roles` has only Ann's own roles, and `ann.get_all_roles()` also those of her groups. `User.objects.with_perm()` raises an error, because rules and grants give permissions too.

A rule can also name a role, [`// the auditor role`](rules.md#relations). Don't rename or delete such a role: nobody would hold it any more, and nothing warns you yet.

Groups are Django's. A group says who belongs together, a role what they may do.

## Sharing one record

A grant gives one user or one group a relation on one record. The rule decides what that relation allows:

```python
note.grants.create(relation="viewer", user=ann)
note.folder.grants.create(relation="editor", group=team)
```

- **The relation** must be one that the rule lists with several types, such as `viewer: auth/user | auth/group#member`. Another name is saved, but allows nothing.
- **To stop sharing,** delete the grant. `created_by` says who gave it.
- **Deleting a record** also deletes its grants.

Someone whose account is disabled has no access, whatever they hold.
