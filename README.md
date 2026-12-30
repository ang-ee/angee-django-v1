# Angee

A framework for building business applications with Django and GraphQL. Each part is an ordinary Django app, and a project installs the ones it needs.

| App | What it does |
|---|---|
| [`angee.base`](src/angee/base/README.md) | The models, fields and querysets that every addon builds on |
| [`angee.graphql`](src/angee/graphql/README.md) | The GraphQL API of every app |
| [`angee.iam`](src/angee/iam/README.md) | Users, roles, and who may do what |
| [`angee.tree`](src/angee/tree/README.md) | Records that lie in one another, such as folders in folders |
| [`angee.provenance`](src/angee/provenance/README.md) | Who did what, and whether it was done already. Only started |
| `angee.server` | Serves a project over HTTP and WebSockets |

[`examples/notes`](src/examples/notes) is a small app that uses them.

This is version 4, which is still being built.

## Working on Angee

[Developer guidelines](docs/DEVELOPER.md): how we write code, and what to avoid.

[Upgrading an addon](docs/UPGRADING.md): from v0 to v1.
