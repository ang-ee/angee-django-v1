# Models

Declare a fact on the model when it is true wherever the record appears. `model_type`, which is `strawberry_django.type` with these facts added, copies it into the schema and names the type after the app and model.

## `class Meta`: the whole model

| Option | Says | When you leave it out |
|---|---|---|
| `title_field` | What names a record in links, pickers and headings. May be a calculated field or property | `title`, `name`, `label` or `display_name`, whichever comes first |
| `search_fields` | What the search box looks in. May reach a linked record: `folder__name`, which clients see as `folder.name` | The title |
| `icon` | The usual icon for a record. A page may use another | A generic icon |
| `ordering` | The default order | Django's rule |
| `verbose_name`, `verbose_name_plural` | What people call it | Django's rule |
| `get_latest_by` | The date behind "recent" | `updated_at` |

The first three are ours, added by `BaseModel`; the others are Django's. Ours never appear in migrations, and `manage.py check` refuses a field or property that doesn't exist. A child model inherits its parent's options and `ordering`, and may set its own.

They reach the client in `@resource` on the type, with the name of the resource. It names only what a client can use: `ordering` has the fields that the resource lists as sortable, `search_fields` those it lists as filterable, and `title_field` and `latest_by` are there when the type shows them.

**A fact belongs in `Meta` only if** it is about the whole model, true wherever the record appears, read by something that works for every model, and not already said by a field, a mixin or Django. So these are not `Meta` options: a status field, start and end dates, columns, an image, an owner, permissions.

## Fields: one value

| Declare | In the schema |
|---|---|
| `verbose_name` | `@label`, used for columns, forms and filters. Without one, the field's name in words |
| `help_text` | The description |
| `TextField`, `DateField`, `BooleanField` and so on | The GraphQL type, which decides the usual editor |
| `ColorField`, `MarkdownField` | `@widget` |
| `MoneyField(currency_field="order.currency")` | `@money` |
| `QuantityField(unit_field="unit")`, `PercentField` | `@unit`, `@percent` |
| `SecretField` | `@secret` on the input. It is never on the type; a `has_…` field says whether it is set |
| `create_only=True` | `@create_only` |
| `ForeignKey` | The linked type, never a bare id. In forms and filters, `@reference` names the type |
| `ForeignKey("self")` named `parent` | The type's own `parent` field, which makes it a tree. [`TreeMixin`](../../tree/README.md) declares it |
| `PositionField(scope="project")` | `@position`: the order people drag records into |

## Choices: one state

| Declare | In the schema |
|---|---|
| `TextChoices` | An enum, with the labels as descriptions |
| `StateChoices` with a `Tone` | `@badge` on the enum value |

## The row

What differs per record is an ordinary field, such as a tag's color.

## Adding a fact

1. Use ordinary GraphQL if it can say it: a type, an enum, a description.
2. Otherwise declare it on the model, as a `Meta` option or a field class.
3. If other models or addons share an ability, make it an [interface](records.md).
4. Otherwise add its directive to `directives.py` and copy it in `model_type`.
5. A type without a model, or a calculated field, takes the same directive by hand: `strawberry_django.field(directives=[Widget(name="markdown")])`.
