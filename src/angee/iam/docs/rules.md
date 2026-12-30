# Rules

An app declares the rules for its models in `permissions.zed`, one `definition` for each model, named after the app and model: `notes/note`. For `ToolGrant` in `agents`, write `agents/tool_grant` or `agents/toolgrant`. Users are always `auth/user`, and groups `auth/group`.

A model has one definition, in one file. `migrate` refuses a second, also from another app.

What no rule allows is refused. A model without a definition is for admins, and for users whose [role](roles.md) covers it.

## Relations

A relation links the record to users, groups or another record:

| Write | It means |
|---|---|
| `relation created_by: auth/user` | One type: the field of that name, which must exist |
| `relation company: arp/company // project.company` | Another field, or a path of fields |
| `relation open_folder: notes/folder // folder where folder.is_open = true` | Only when the condition holds |
| `relation viewer: auth/user \| auth/group#member` | Several types: granted, by [sharing](roles.md#sharing-one-record) the record |
| `relation parent: any` | A record of [any type](#a-parent-of-any-type): the `GenericForeignKey` of that name |
| `relation staff: auth/group#member // the staff group` | Everyone in the group `staff`, for every record |
| `relation auditor: iam/role#member // the auditor role` | Everyone with the role `auditor`, for every record |
| `relation public: auth/group#member // the staff group where visibility = public` | Everyone in the group `staff`, for records where the condition holds |

`auth/group#member` means the members of a group.

A condition is `field = value` or `field != value`. Separate several with a comma and a space. The field belongs to this record; write `folder.is_open` for a field of its folder. A value is one word without quotes, or `true`, `false`, `null` or `""`.

In Zed the part after `//` is a comment, and SpiceDB ignores it. Here it says where the relation comes from, so a remark goes on a line of its own.

### Trees

If the model has [`TreeMixin`](../../tree/README.md), a permission can come down from the parent:

```
definition notes/folder {
    relation created_by: auth/user
    relation parent: notes/folder
    relation viewer: auth/user | auth/group#member

    permission view = created_by + viewer + parent->view
}
```

Whoever may view a folder may now view every folder below it, at any depth. Moving a folder or sharing one counts from the next query.

The parent must give the same permission, as one part of the sum: `view = … + parent->view`. Two permissions that need each other, `parent->view` inside `&`, and a condition on `parent` are refused, because the permission would depend on itself.

### A parent of any type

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

## Permissions

| Write | Who |
|---|---|
| `viewer` | Those who hold the relation |
| `change` | Those with this model's other permission |
| `folder->view` | Those who may view the folder. `folder` alone is refused, because a folder isn't a user |
| `a + b` | Either |
| `a & b` | Both |
| `nil` | Nobody but admins, and users whose role covers it |

`+` goes before `&`, as in Python: `a + b & c` is `(a + b) & c`. Write the brackets.

There is no "except". When fewer users may see some records, give those a relation of their own:

```
relation ordinary_company: arp/company // company where is_cost = false
relation cost_company: arp/company // company where is_cost = true

permission view = ordinary_company->view_analytics + cost_company->view_costs
```

One permission doesn't include another by itself. Write `view = change + …` if whoever may change a record may also view it.

## Editing rules in a running project

`manage.py check` finds mistakes in every `permissions.zed`. Django runs it before each `migrate`, so a wrong rule stops it before anything changes.

`manage.py migrate` then copies the files to the `Rule` table, and only the table counts from then on. A changed file does nothing until the next `migrate`, which also deletes the rules that no file has any more. An edited rule stays, and does nothing while its app is gone. A link to a record of a removed app gives nobody access, and `migrate` refuses it until the rule is corrected.

A rule can also be edited in the table. It applies from the next query, and `migrate` leaves an edited rule alone:

```python
rule = Rule.objects.get(type="notes/note")
rule.text = "..."  # the lines between the braces
rule.save()
```

**`save()` refuses a bad rule:** one with a field, relation or permission that doesn't exist, a link used as if it were a user, a field that links to another type or has a `to_field`, a name that is written twice, a second rule for the same model, or a permission that depends on itself. A queryset's `update()` and `bulk_create()` don't check, so don't edit rules with them: a rule that can't be read stops every filtered query.

A renamed field is caught in the same way: the relation with its old name is refused by the next `migrate`.
