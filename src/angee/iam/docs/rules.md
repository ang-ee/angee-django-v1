# Rules

An app declares the rules for its models in `permissions.zed`, one `definition` for each model, named after the app and model: `notes/note`. For `ToolGrant` in `agents`, write `agents/tool_grant`.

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

What no rule allows is refused. A model without a definition is for admins, and for users who have Django's permission for it, such as `notes.view_note`.

A model has one definition, in one file. `migrate` refuses a second, also from another app.

## Relations

A relation links the record to users or to another record. Most are the model field of that name:

| Write | It means |
|---|---|
| `relation created_by: iam/user` | The user in the field `created_by`. A many-to-many field works too |
| `relation folder: notes/folder` | The record in the field `folder` |
| `relation parent: any` | A record of [any type](#a-parent-of-any-type): the `GenericForeignKey` of that name |

The others are no fields:

| Write | It means |
|---|---|
| `relation viewer: iam/user \| iam/group#member` | A [role](roles.md): the users and groups it was given to, on this record or on the system |
| `relation viewer: iam/user \| iam/group#member \| iam/system#viewer` | The same, and whoever is a viewer of [the system](#the-system) |
| `relation staff: iam/group#member` | Everyone in the group `staff`, for every record |
| `relation system: iam/system` | The system, for `system->editor` in a permission |
| `relation published: iam/user:* with notes/published` | Every signed-in user, for the records where the [caveat](#caveats) holds. Without `with …`: for every record |

If the field doesn't exist, or leads to another type, the rule is refused. So is a role with the name of a field.

## Permissions

| Write | Who |
|---|---|
| `created_by` | The user in that field |
| `viewer` | Those with that role |
| `folder->view` | Those who may view the folder |
| `system->editor` | Those with that role on the system |
| `change` | Those with this model's other permission |
| `a + b` | Either |
| `a & b` | Both |
| `nil` | Nobody but admins, and users who have Django's permission for every record |
| `self` | The user themselves, in the rule for `iam/user` |

Write brackets whenever `+` and `&` appear together, such as `(a + b) & c` or `a + (b & c)`. Mixing them without brackets is refused.

One permission doesn't include another by itself. Write `view = change + …` if whoever may change a record may also view it.

### From one record to another

`folder->view` passes access on, as a project in Google Cloud does to what is in it. A company can have finer roles and permissions than `viewer` and `view` for this:

```
definition arp/company {
    relation accountant: iam/user | iam/group#member
    relation auditor: iam/user | iam/group#member

    permission change_ledger = accountant
    permission view_ledger = change_ledger + auditor
}

definition accounting/entry {
    relation company: arp/company

    permission change = company->change_ledger
    permission view = company->view_ledger
}
```

Now an auditor of one company may view the accounting entries of that company.

A longer way goes through the model in between. An attempt belongs to a step and the step to a run, so the step passes it on:

```
definition workflows/step {
    relation run: workflows/run
    permission view = run->view
}

definition workflows/attempt {
    relation step: workflows/step
    permission view = step->view
}
```

### The system

The system is the parent of every record. Its [roles](roles.md#the-system) are in the rule for `iam/system`, which has no permissions of its own.

`system->admin` gives every permission. That always counts, so don't write it. For the others, name the system role where you need it:

- **In a role,** as in `relation editor: iam/user | iam/group#member | iam/system#editor`. System editors are then editors here, with all that this role gives.
- **In one permission,** if no role fits:

```
definition notes/note {
    relation system: iam/system
    relation created_by: iam/user

    permission view = created_by
    permission publish = system->editor
}
```

### Single fields

A permission named `change_` and a field protects changing that field:

```
permission change_pinned = folder->change
```

Whoever wrote a note may change its title, while only those who may change the folder can pin it. Fields without a permission of their own follow `change`, and [fields that give access](permissions.md#fields-that-give-access) need more.

To hide sensitive fields from some users, put them on a related [`OneToOneField` model](permissions.md#hiding-sensitive-fields) with its own `view` rule. Obsolete `view_<field>` permissions targeting a concrete field are rejected when saving or checking rules.

`manage.py check` also warns about a `change_` name for a field that doesn't exist, or an unused `view_` name that doesn't match a field. It would protect nothing.

## Caveats

A caveat is a condition on the fields of the record. It goes with `iam/user:*`:

```
caveat notes/published(status string) {
    status == "published"
}

definition notes/note {
    relation staff: iam/group#member
    relation published: iam/user:* with notes/published

    permission view = staff & published
}
```

Everyone in the group `staff` may view the published notes.

- **The parameters** are fields of the model that uses the caveat. Several models can share one.
- **The condition** may use `==`, `!=`, `&&`, `||`, `!` for a yes/no field, and `null`. A parameter that can be `null` has the type `any`.

There is no "except", and no `-`: after it, a mistake would give access instead of refusing it. When fewer users may see some records, say who may see which:

```
permission view = (company->view_analytics & ordinary) + (company->view_costs & cost)
```

Here `ordinary` and `cost` are relations with a caveat.

## Trees

If the model has [`TreeMixin`](../../tree/README.md), a permission can come down from the parent:

```
definition notes/folder {
    relation parent: notes/folder
    relation viewer: iam/user | iam/group#member

    permission view = viewer + parent->view
}
```

Whoever may view a folder may now view every folder below it, at any depth. Moving a folder or giving a role on one counts from the next query.

The parent must give the same permission, as one part of the sum: `view = … + parent->view`. Two permissions that need each other, and `parent->view` inside `&`, are refused, because the permission would depend on itself.

## A parent of any type

A file can belong to an order, a task or something else, so its parent is a `GenericForeignKey`. Django lets it lead to any model. A rule follows it only to models that declare the link back, with Django's `GenericRelation`:

```python
class File(BaseModel):
    parent_type = models.ForeignKey("contenttypes.ContentType", models.CASCADE)
    parent_id = models.PositiveBigIntegerField()
    parent = GenericForeignKey("parent_type", "parent_id")


class Order(BaseModel):
    files = GenericRelation("storage.File", "parent_id", "parent_type")
```

```
definition storage/file {
    relation parent: any
    permission view = parent->view
}
```

Whoever may view the order may now view its files, and `order.files.all()` works. An app can add such a link to its own models without a change to `File` or its rule. Django also deletes the files together with the order.

## Rules in the database

`manage.py migrate` copies the files to two tables, and only the tables count from then on: `ZedDefinition` has one row for each model, and `ZedCaveat` one for each caveat. Its field `content` holds the rule as JSON, so no request has to read Zed. For the note at the top of this page:

```json
{
  "relations": [
    {"name": "created_by", "types": ["iam/user"]},
    {"name": "folder", "types": ["notes/folder"]},
    {"name": "viewer", "types": ["iam/user", "iam/group#member"]},
    {"name": "editor", "types": ["iam/user", "iam/group#member"]}
  ],
  "permissions": [
    {"name": "view", "ways": [["change"], ["viewer"], ["folder->view"]]},
    {"name": "add", "ways": [["folder->change"]]},
    {"name": "change", "ways": [["delete"], ["editor"], ["folder->change"]]},
    {"name": "delete", "ways": [["created_by"], ["folder->delete"]]},
    {"name": "share", "ways": [["delete"]]}
  ]
}
```

Each inner list of `ways` is one way to get the permission, and needs everything in it: `a + (b & c)` becomes `[["a"], ["b", "c"]]`.

The Zed text, and the graph in GraphQL (`iam_zed_definitions` in the schema `console`), are made from this. Only admins see any of it.

### Editing a rule

```python
from angee.iam import zed

print(ZedDefinition.objects.get(name="notes/note").as_zed())  # the rule as text, without comments
zed.save(text)
```

`zed.save` takes one or more definitions and caveats, and saves all of them or none. It refuses anything that doesn't fit the models or the other rules. The change applies from the next query.

An edited rule has `is_edited`, and `migrate` leaves it alone. To go back to the app's version, clear that and run `migrate`:

```python
ZedDefinition.objects.filter(name="notes/note").update(is_edited=False)
```

If a rule in the table can't be used, for example because somebody changed the table by hand, it gives nobody access. The log says why, and admins can still work.

### When an app changes its rules

| | What happens |
|---|---|
| `manage.py check` | Finds mistakes in every `permissions.zed` |
| `manage.py check --database default` | Also finds edited rules that don't fit the models any more. `migrate` runs it before it changes anything |
| `manage.py migrate` | Copies the files to the tables, makes the roles, deletes the rules that no file has any more, and names the edited rules that differ from the app's |
