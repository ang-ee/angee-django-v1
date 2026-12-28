# Clients

```sh
manage.py export_schema angee.graphql.schema --path schema.graphql
```

The React build reads this file and generates typed queries, lists, filters and forms from it. MCP reads the same schema in Python.

Read the exported file, not introspection: GraphQL introspection leaves out where directives are used.

A link to a record's page comes from Django's `get_absolute_url`.
