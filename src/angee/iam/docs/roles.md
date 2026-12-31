# Roles and grants

A **role** says what someone may do. A **grant** gives a role to a user or a group, on one record or on the whole system. Roles are given this way in [Google Cloud IAM](https://docs.cloud.google.com/iam/docs/overview) too: there, the organization is above everything.

## Roles

The roles of a model are in its rule. A role is a relation that can be given to users and groups:

```
definition notes/note {
    relation viewer: iam/user | iam/group#member
    relation editor: iam/user | iam/group#member

    permission view = change + viewer
    permission change = editor
}
```

A note has two roles here. The permissions say what each may do: a viewer may view the note, and an editor may change and view it.

There is a `Role` for each of them, made when the rule is saved, for example by `manage.py migrate`. The name is written as in SpiceDB: `notes/note#viewer`. Everyone may view the roles, to choose one.

To make a role that may do something new, [edit the rule](rules.md#editing-a-rule): add a relation, and name it in the permissions it should give.

## The system

The system is above every record, and has roles of its own. They are in the rule for `iam/system`:

| Role | Whoever has it |
|---|---|
| `iam/system#admin` | May do everything. Every permission of every model includes it, and no rule has to mention it |
| `iam/system#editor` | Has the roles that name `iam/system#editor` |
| `iam/system#viewer` | Has the roles that name `iam/system#viewer`. A system editor is also a system viewer |

A role names the system roles that include it, in its own rule:

```
definition notes/note {
    relation viewer: iam/user | iam/group#member | iam/system#viewer
    relation editor: iam/user | iam/group#member | iam/system#editor
}
```

So a system viewer is a viewer of every note. A model that doesn't name `iam/system#viewer`, such as one for private mail, stays closed to them. [More in Rules](rules.md#the-system).

To add a system role, [edit the rule](rules.md#editing-a-rule) for `iam/system`.

## Roles that imply others

An admin can let any role imply others, also of other models, while the system runs:

```python
office = Role.objects.create(name="office")
office.implies.set(Role.objects.filter(name__in=["arp/company#accountant", "arp/company#seller"]))
```

Whoever has the role `office` has both, and what those imply, at any depth. It counts at once.

They are held at the same place. `office` in one company gives both roles in that company, and `office` on the system gives them in every company. A role that would imply itself is refused, even when the loop goes through both a rule and `Role.implies`.

## Grants

```python
viewer = Role.objects.get(name="notes/note#viewer")

note.grants.create(role=viewer, user=ann)  # this note
Grant.objects.create(role=viewer, group=support)  # on the system: every note
company.grants.create(role=office, group=back_office)  # accountant and seller in this company
```

- **On a record,** a role counts for that record, and for others as their rules say. If the rule for notes has `folder->view`, a viewer of a folder may view the notes in it.
- **Without a record,** it is on the system, and counts for every record of the role's model.
- **Grants add up.** None takes away what another gives.
- **To take a role back,** delete the grant. `created_by` says who gave it.
- **Deleting a record** also deletes its grants.

### Who may give a role

Sharing a note is giving a role on it. Whoever has the permission `share` on a record gives and takes roles on it, and sees who has them. The rule of the record says who that is:

```
permission share = delete
```

By default, delegation (`add` / `change`) requires non-admins to already hold the permissions of the role they grant, and the role must belong to that record's concrete model. Revocation (`delete`) is governed separately by `iam/grant`'s `delete` permission (`record->share`), because removing a grant cannot escalate access. Admins can grant any role, and only admins give roles on the system unless the `iam/grant` rule says otherwise.

This is itself a rule, the one for `iam/grant`, and you can edit it.

## Groups

A group says who belongs together, and a role what they may do. Give the role to the group, and all its members have it.

Groups are Django's. `iam.Group` and `iam.Permission` are proxies of Django's models: the same tables, but protected by rules. So `user.groups` works as in any Django project.

**Django's own permissions** work too. One given with `user.user_permissions` or `group.permissions` counts for every record, and the rule isn't asked: whoever has `calendar.view_event` sees every event, also the private ones. To let someone see every event that the rule allows a viewer, give the role `calendar/event#viewer` without a record.

Users may view themselves and the groups they are in. So `select_related("created_by")` gives `None` for the author of somebody else's note. To show users to each other, give a group the permission `iam.view_user`, or edit the rule for `iam/user`.

## Admins

```sh
manage.py createsuperuser
```

This gives the new user the role `iam/system#admin`. There is no separate superuser column: `user.is_superuser` says whether they have that role, directly, through a group, or through a role that implies it. An admin makes another by granting it.

If a rule in the database is damaged, only admins can work with the records of that model, until it is saved again. The graph of the rules shows `system->admin` as one way to get each permission.

Whoever may edit rules, or what a role implies, can give themselves any permission. So leave that to admins.

## Asking

```python
user.has_perm("notes.change_note", note)  # this note
user.has_perm("notes.change_note")  # every note
user.has_module_perms("notes")  # any whole-model permission in this app
user.get_all_permissions()  # Django permissions and those the rules give on whole models
```

`User.objects.with_perm()` raises an error, because rules and roles give permissions too.

Someone whose account is disabled has no access, whatever roles they have.
