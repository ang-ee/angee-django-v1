# Clients

```sh
manage.py export_schema angee.graphql.schema --path schema.graphql
```

The command comes from Strawberry Django, so `strawberry_django` must be in `INSTALLED_APPS`.

The React build reads this file and generates typed queries, lists, filters and forms from it. MCP reads the same schema in Python.

Read the exported file, not introspection: GraphQL introspection leaves out where directives are used.

With `DEBUG` on, `/graphql/` opens GraphiQL in a browser, to try queries.

A link to a record's page comes from Django's `get_absolute_url`.
