# Upgrading an addon from v0 to v1

v0 is version 3 of Angee, v1 is version 4. An addon stays an ordinary Django app, and most of the work is deleting code. [`examples/notes`](../src/examples/notes) is a finished one.

## In this order

1. **Requirements:** list only the addons you use in `pyproject.toml`. [Some don't exist yet](#not-in-v1-yet).
2. **Models:** change the base classes and mixins.
3. **Rules:** rewrite `permissions.zed`.
4. **API:** split `schema.py` into a file for each schema.
5. **Check:** `manage.py compose`, `makemigrations`, `check`.

## Models

```python
# v0
class Note(AuditMixin, OptimisticLockMixin, AngeeDataModel, concrete=True):
    sqid_prefix = "nte_"

    class Meta:
        abstract = True
        rebac_resource_type = "notes/note"

# v1
class Note(VersionedMixin, BaseModel):
    class Meta:
        icon = "note"
```

**Remove `abstract = True`.** In v1 it makes a mixin without a table, as in Django.

| v0 | v1 |
|---|---|
| `AngeeModel`, `AngeeDataModel` | `BaseModel` |
| `SqidMixin`, `sqid_prefix` | In `BaseModel`. The prefix is the app and model: `notes_note_…` |
| `TimestampMixin` | `TimeStampedMixin`, in `BaseModel` |
| `AuditMixin` | `UserStampedMixin`, in `BaseModel`. Filled in by itself |
| `OwnerMixin` | `created_by`, or a `ForeignKey` of your own if the owner can change |
| `OptimisticLockMixin`, with `revision` | `VersionedMixin`, with `version` |
| `HierarchyMixin`, `HierarchyQuerySet` | [`TreeMixin`](#trees). The queryset comes with it |
| `StateTransitionsMixin`, `StateTransitions` | Not needed: `BaseModel` and `django-fsm` do it |
| `AngeeManager`, `AngeeQuerySet` | `BaseQuerySet.as_manager()` |
| `AngeeUnscopedManager`, `Note.unscoped_objects` | `UnscopedManager`, `Note.unscoped`. Every model has it |
| `Composable, extends="notes.Note"` | `BaseModel, extends="notes.Note"` |
| `concrete=True` | The default |

All but `TreeMixin` are in [`angee.base.models`](../src/angee/base/README.md).

| Instead of | Write |
|---|---|
| `apps.get_model("notes", "Note")` | `from notes.models import Note`, [except in `models.py`](../src/angee/base/README.md#using-a-model) |
| A `save()` that calculates a field | `@computed`, from `django-computedfields` |
| `@transition(..., on_success=save_state)` | `@transition` from `django_fsm`, and `save()` after calling it |
| `TextChoices` for a status | `StateChoices`, with a `Tone` for each state |
| `angee_widget` on a field class | `widget` |
| `public_id_of(note)` | `note.sqid` |
| `instance_from_public_id(Note, id)` | `Note.objects.get(sqid=id)` |
| An exception of your own | [Django's](../src/angee/graphql/docs/errors.md), such as `ValidationError` |

### Trees

`HierarchyMixin` is now `TreeMixin`, from [`angee.tree`](../src/angee/tree/README.md). It keeps a link to all `ancestors` instead of a `path`, so ordinary filters do the rest:

| v0 | v1 |
|---|---|
| `class Folder(HierarchyMixin, AngeeDataModel)`, `class Meta(HierarchyMixin.Meta)` | `class Folder(TreeMixin, BaseModel)`. `Meta` needs nothing |
| `hierarchy_scope_fields = ("drive",)` | Not in v1 yet. Check it in `clean()` |
| `Folder.objects.subtree_of(folder)`, with the folder itself | `Folder.objects.filter(ancestors=folder)`, **without it** |
| `Folder.objects.ancestors_of(folder)` | `folder.ancestors.all()` |
| `folder.is_within(other)` | `folder == other or folder.ancestors.contains(other)` |
| `order_by("path")` on the ancestors | `folder.get_ancestors()`, from the top down |
| `folder.reparent(parent)` | `folder.parent = parent`, and `folder.save()` |
| `create_forest(rows)` | `bulk_create(rows)` for each level, from the top |

## Permissions

| v0 | v1 |
|---|---|
| `read`, `write`, `create` | `view`, `change`, `add` |
| `auth/user`, `auth/group` | `iam/user`, `iam/group` |
| `owner: auth/user // rebac:field=owner` | `owner: iam/user`: a relation is the field of that name |
| `folder: notes/folder // rebac:field=parent` | `parent: notes/folder` |
| `reader: auth/user \| auth/group#member` | A [role](../src/angee/iam/docs/roles.md): `viewer: iam/user \| iam/group#member` |
| `admin: angee/role // rebac:const=admin`, `admin->member` | Remove both: [`iam/system#admin`](../src/angee/iam/docs/roles.md#the-system) gives every permission |
| `editor: notes/role // rebac:const=editor` | `editor: iam/user \| iam/group#member`, granted on the system, which means without a record |
| `relation member: angee/role:admin#member \| auth/user` | `role.implies.add(other)`, or [name the system role](../src/angee/iam/docs/rules.md#the-system) in the relation |
| `lineage: storage/folder // rebac:lineage={…}`, `lineage->viewer` | `parent: storage/folder`, and [`parent->view`](../src/angee/iam/docs/rules.md#trees) in `permission view` |
| `permissions.extends.zed` | Not possible: a model has one rule. For a parent of any type, use [`relation parent: any`](../src/angee/iam/docs/rules.md#a-parent-of-any-type) |
| `viewer - banned` | There is no `-`. Say who may, with a [caveat](../src/angee/iam/docs/rules.md#caveats) |
| `read__remark` | A related [`OneToOneField` model](../src/angee/iam/docs/permissions.md#hiding-sensitive-fields) with its own `view` rule |
| `write__pinned` | [`change_pinned`](../src/angee/iam/docs/permissions.md#restricting-edits-to-a-field) |
| `note.with_actor(user).has_access("write")` | `user.has_perm("notes.change_note", note)`. Not needed before a write, because [`save()` asks by itself](../src/angee/iam/docs/permissions.md#adding-changing-and-deleting) |
| The same at the start of a method | [`@permission_required`](../src/angee/iam/docs/permissions.md#methods) |
| `authenticated` | `everyone: iam/user:*` |
| `with actor_context(user):`, `.with_actor(user)` | `with user_context(user):` |
| `with system_context(reason=…):` | `with sudo():` |
| `rebac_grantable`, `grant_record_access()` | `note.grants.create(role=viewer, user=ann)` |

More in [Rules](../src/angee/iam/docs/rules.md) and [The current user](../src/angee/iam/docs/current-user.md).

## GraphQL

`schema.py` becomes `schema/console.py`, `schema/public.py` and so on, next to an empty `schema/__init__.py`. The `schemas` dictionary becomes ordinary classes:

```python
@model_type(models.Note)
class Note:
    id: auto
    title: auto


notes = hasura_resource(Note, model=models.Note, name="notes_notes", id_column="sqid", ...)


@strawberry.type
class Query(notes.query):
    pass


@strawberry.type
class Mutation(notes.mutation):
    publish_notes_note = method_mutation(notes, models.Note.publish)


@strawberry.type
class Subscription(notes.query):
    pass
```

| v0 | v1 |
|---|---|
| `@strawberry_django.type(Note)`, `AngeeNode` | `@model_type(models.Note)`, and `id: auto` |
| `hasura_model_resource` | `hasura_resource`, from `strawberry_django_hasura` |
| `AngeeHasuraWriteBackend`, `public_id_fields` | Not needed |
| `changes(Note, field="noteChanged")` | `class Subscription(notes.query)`: any query can be [live](../src/angee/graphql/docs/live-updates.md) |
| A mutation with `ActionResult` | [`method_mutation`](../src/angee/graphql/docs/mutations.md), which answers with the record |
| `type_extensions`, `input_extensions` | [`model_type(Note, extend=True)` and `notes.extend(…)`](../src/angee/graphql/docs/extensions.md) |

**Names change for clients.** They start with the app: `NoteType` becomes `NotesNote`, and `notes` becomes `notes_notes`.

### Directives

v0 wrote facts for React to a `metadata.json`. In v1 they are directives in the schema itself, and nearly all come from the model:

| Directive | Says | Comes from |
|---|---|---|
| `@resource` | Name, icon, title, search fields and order | [`class Meta`](../src/angee/graphql/docs/models.md#class-meta-the-whole-model) |
| `@label` | What people call a field | `verbose_name` |
| `@widget` | How to show and edit it | The field class, such as `MarkdownField` |
| `@badge` | The tone of a state | `StateChoices` |
| `@transition` | From which statuses a mutation works | `@transition` |
| `@reference` | What an id points to | The link, or by hand on an argument |
| `@destructive` | Ask first | `directives=[Destructive()]` |

So `record_representation` becomes `title_field`, and `record_search_fields` becomes `search_fields`, both in `Meta`. Columns and subtitles belong to the page in React.

A client can write `@preview` on any mutation, to see what it would do.

## Existing data

- **Public ids change,** because their prefix does. Links and ids saved elsewhere no longer work.
- **`revision` becomes `version`.** Write `migrations.RenameField` by hand. `makemigrations` would drop the column and add a new one, because the field has another class.
- **`path` is gone from trees.** Call `rebuild_ancestors(Folder)`, from `angee.tree.management`, after migrating. It fills `ancestors` from `parent`.
- **`is_superuser` is no longer a column.** Grant those users the role `iam/system#admin`.
- **Shares** are in v0's own tables. Create a grant with a role for each.

## Not in v1 yet

- **In `iam`:** grants that expire, and mutations for grants, roles and rules.
- **In `graphql`:** `display_name`, and interfaces for any record.
- **Fields:** `EncryptedField`, `ImplClassField`, `ColorField`, `FractionalRankField`.
- **For models:** trash, merging and history, and a tree that stays in one drive or company.
- **For addons:** `resources/` with data to load, `web/` with React, test helpers, workflows and MCP tools.
- **Every other addon,** such as `messaging`, `storage` and `agents`.
