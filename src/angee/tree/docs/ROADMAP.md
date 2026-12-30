# Roadmap

`angee.tree` is meant to become a library for any Django project. What is left for Angee is then a small mixin in `angee.base`, and this addon goes away.

## Why a library

Storing all ancestors in a table is a known pattern, a closure table. We found no maintained Django library for it.

Ours is plain Django: `ancestors` is a `ManyToManyField`, so filters, joins and `Prefetch` work on it, and `iam` can filter it. `save()` moves a record.

## Libraries we looked at

As of December 2026:

| Library | How it stores the tree | Why we don't use it |
|---|---|---|
| `django-closuretree` | A closure table | Last release in 2017. It needs a part of Django that was removed in 3.0 |
| `django-closure-tree` | Only `parent`, with a database view of the ancestors | Last release in 2018, and only for PostgreSQL. The view works out the tree in each query |
| `django-tree` | A path, in one column | The closest one. Slow for a user with many folders of their own, see below. On PostgreSQL each model needs a trigger, added to its migration by hand |
| `django-tree-queries` | Only `parent` | It works out the whole tree in each query: 72 ms with 100,000 folders. It also brings its own query class, where `iam` needs `PermissionQuery` |
| `django-treebeard` | A path, numbers or `parent`, as you choose | Records are created and moved with its own methods, such as `add_child()` and `move()` |
| `django-mptt` | Numbers from left to right | One change renumbers many records, and its own documentation warns that two changes at once can damage the tree |
| `django-treenode` | Lists of ids, as text | A query can't join on them, and a change updates the lists of other records too |
| `django-fast-treenode` | A path, as text | Large, with its own admin, API and cache. It had a closure table until version 3, and left it because of its size and the second model to maintain |
| `django-ltree` | PostgreSQL's `ltree` | Only for PostgreSQL. We test on SQLite too |

**`django-tree` is the one to compare with again** before we publish our own. It is maintained, works on PostgreSQL, SQLite, MySQL and Oracle, orders siblings and allows `update()`. With 100,000 folders and 200,000 files on PostgreSQL, both gave the same records:

| | Ours | `django-tree` |
|---|---|---|
| The newest 50 files, for a user with 20 shared folders | 34 ms | 113 ms |
| The same, with 2 folders at the top | 1 ms | 1 ms |
| The same, with 2,000 folders of their own | **9 ms** | **2,373 ms** |
| Counting the folders they may view | 41–45 ms | **5–8 ms** |
| Creating 100,000 folders | 6.3 s | **3.2 s** |

The third row decides it for us. Whoever creates folders may view them, so many users have a rule that starts from thousands of folders, and lists of files are what they open most.

## The split

| Where | What |
|---|---|
| The library | `TreeMixin` and `TreeQuerySet` on Django's own `QuerySet`, all of `ancestors.py`, and the checks |
| `angee.base` | A `TreeMixin` that joins the library's queryset to `BaseQuerySet` and its manager to `unscoped`, as `VersionedMixin` does with `ool` |
| `angee.iam` | Nothing new. It imports `TreeMixin` from `angee.base.models` |

Only two things tie the code to Angee now: `BaseQuerySet` and `UnscopedManager`, both in `models.py`. With Django's own classes in their place, it kept 1,200 random trees right in a project without Angee, on SQLite. The mixin that joins the two hasn't been tried yet.

## Steps

1. **Use it in real models first,** such as storage folders and knowledge pages. They show what is missing.
2. **Make the library** in a repository of its own, next to `django-compose`. Its first tests are random trees compared with a walk along `parent`, and several writers at once on PostgreSQL.
3. **Move `TreeMixin` to `angee.base`,** on top of the library, and remove this addon. For an app, only the import changes. The tables stay the same.
4. **Publish it** on PyPI.

## To decide

- **The name.** `django-tree` is taken.
- **Whether a library is still needed,** if `django-tree` becomes fast for many folders.
- **Staying in one drive, vault or company.** v0 had this as `hierarchy_scope_fields`. It also has to cover a record with others below it that changes its drive, and moving a whole tree to another one.
- **An order between siblings.** Perhaps not here, but with a `PositionField`.

## Limits that stay

The table has one row for each record and each of its ancestors. That suits folders, pages and accounts, which are rarely more than 20 levels deep. It doesn't suit trees with hundreds of levels, and moving a very large branch writes many rows.
