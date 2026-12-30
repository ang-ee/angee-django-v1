# angee.tree

Records that lie in one another, such as folders in folders, tasks with subtasks or account groups. It has a mixin and no models of its own.

List `TreeMixin` first:

```python
from angee.base.models import BaseModel
from angee.tree.models import TreeMixin


class Folder(TreeMixin, BaseModel):
    name = models.CharField(max_length=200)
```

## Using it

| Write | To get |
|---|---|
| `folder.parent`, `folder.children.all()` | One step up or down |
| `folder.get_ancestors()` | All above it, from the top down, for breadcrumbs |
| `Folder.objects.filter(ancestors=folder)` | All below it, at any depth, without the folder itself |
| `Note.objects.filter(Q(folder=folder) \| Q(folder__in=folder.descendants.all()))` | The notes in it or anywhere below it |
| `folder.parent = other`, then `folder.save()` | The folder moves, with all below it |

Don't write `Q(folder__ancestors=folder)` in place of `folder__in`. Together with `|`, a note would come back once for each folder above it, and sums would be too high.

## How it works

`parent` is an ordinary `ForeignKey`. `ancestors` is a `ManyToManyField` that `save()` keeps right, so a query needs no recursion. That makes reading fast, also with 100,000 folders. Moving a folder writes one row for each pair of a record that moves and a record above it.

## Rules

- **`save()` refuses a loop,** with a `ValidationError`: a folder can't lie in itself, or in one below it.
- **`update(parent=…)` is refused,** and so are `bulk_update` and `folder.children.set(…)`, which use it. Move records with `save()`.
- **`bulk_create()`** needs parents that exist already. Create a whole tree one level at a time, from the top.
- **Deleting a folder with others in it** is refused, unless they are deleted together. For another choice, declare `parent` in your model with `CASCADE` or `PROTECT`.
- **When a model with records becomes a tree,** run `Folder.unscoped.rebuild_ancestors()` once.
- **In a data migration that writes `parent`,** models don't have our managers. Call the function `rebuild_ancestors(apps.get_model("notes", "Folder"))` from `angee.tree.ancestors` instead.
- **Two users who move folders at once** wait for each other. If each waits for the other, PostgreSQL stops one of them with an `OperationalError`.

## Permissions

With `iam` installed, [a rule can follow the tree](../iam/docs/rules.md#trees): whoever may view a folder may view all below it.

## Read more

[Roadmap](docs/ROADMAP.md): how this becomes a library, and the existing ones we looked at.
