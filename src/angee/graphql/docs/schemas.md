# Schemas

A project can offer several schemas, for example one for the people who work in it and one for its visitors. An app says what it offers in a file with the name of the schema:

```
notes/schema/console.py    /graphql/console/
notes/schema/public.py     /graphql/public/
```

The project says which schemas it has. Each gets its own address, for HTTP and WebSockets, once an app has a file for it:

```python
# settings.py
GRAPHQL_SCHEMAS = ["console", "public", "partner"]
```

The names are yours. Without the setting they are `console` and `public`. A name that `angee.graphql.schemas` already uses, such as `settings`, can't be [exported](clients.md).

`manage.py check` refuses a plain `schema.py`, and warns about a file with a `Query` whose name isn't in the setting.

Each file has its own `Query`, `Mutation`, `Subscription` and `types`, and needs only those it uses. An app takes part in the schemas it has a file for.

## Types of its own

A file can declare its own types and resources. Here, only the fields that visitors may know about:

```python
# notes/schema/public.py
@model_type(models.Note)
class Note:
    id: auto
    title: auto
    body: auto

    @classmethod
    def get_queryset(cls, queryset, info):
        return queryset.filter(status=models.Note.Status.PUBLISHED)


notes = hasura_resource(
    Note,
    model=models.Note,
    name="notes_notes",
    id_column="sqid",
    filterable=["id", "title"],
    sortable=["title"],
    aggregatable=[],
    insert=False,
    update=False,
    delete=False,
)


@strawberry.type
class Query(notes.query):
    pass
```

## Shared types

It can also use those of another schema:

```python
# notes/schema/public.py
from notes.schema.console import notes


@strawberry.type
class Query(notes.query):
    pass
```

What another app adds then depends on how it adds it:

- **Fields of a type** (`extend=True`) appear only in the schemas that list the class in their `types`.
- **Filters, sorting and form fields** (`notes.extend(...)`) appear wherever the resource is used. A schema that shares it can then filter by the field and write it, even if its type doesn't show it.

So a schema for outsiders is safer with a resource of its own, which nobody extends by accident.

## Permissions

The schema only decides what can be asked for. Which records somebody may see is still up to the [ORM](permissions.md).
