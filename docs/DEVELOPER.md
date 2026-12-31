# Developer guidelines

Angee is a set of Django apps. A Django or Strawberry engineer should be able to read our code without learning anything about us first.

This page holds what we learned while building it. Add to it when you learn something that the next person would get wrong too: one line, with the reason.

## Before you build a mechanism

1. **Find out how Django does it.** Open its source: `contrib.auth`, `contenttypes` and `sites` have solved most of what an app needs. For the API, look at Strawberry Django.
2. **Use the same shape and the same words.** If you can't, say why in a comment.
3. **Look at the whole before you move a piece.** Fixing one odd spot at a time leaves you with a new set of odd spots.
4. **If you can foresee a pattern, set it early,** even with only one caller. The next person will copy what is there. Name the uses you expect; if you can't, keep it simple.

## Where code goes

| What | Where | Not |
|---|---|---|
| A question about one record | A method on the model: `user.get_all_permissions()` | A queryset or class method that takes the record: `Role.objects.held_by([user])` |
| A question about many records | A queryset method, so that it can be combined with filters | A class method |
| Work on the whole table, such as loading it | A manager, or a function in `management.py` if it runs in a migration or after `migrate` | A class method |
| What a field does on every save | The field, in `pre_save` | The model |
| A mistake in a file or setting | A check for `manage.py check`, which runs before `migrate` | An error halfway through `migrate` |
| Who is asking, for each request or WebSocket | Middleware | Every view or consumer |

A queryset lives in the same file as its model.

## Imports

- **All at the top of the file,** with two exceptions: functions in `apps.py`, because the models must be loaded first, and `asgi.py`, because Django must load the apps first. A library that only commands need is also loaded there, so that web processes do without it.
- **No circles.** A circle means that one module does two jobs. Split it, for example into reading data and deciding what it means. Don't hide the circle in a function or behind `apps.get_model()`.

## What the linters enforce

`uvx prek run --all-files` runs them all. Claude runs them after every edit, and GitHub on every push.

| What | Set in |
|---|---|
| Style, unused code, common Python and Django mistakes, swallowed exceptions | ruff, in [`pyproject.toml`](../pyproject.toml) |
| Type annotations on every function | ruff, in [`pyproject.toml`](../pyproject.toml) |
| Imports only at the top, also not hidden in `if`, `try` or `import_module("…")`. Exceptions: `apps.py` and `asgi.py` | ruff, and [`rules/imports.yml`](../rules/imports.yml) |
| No circular imports | import-linter, in [`pyproject.toml`](../pyproject.toml) |
| Safe GitHub workflows | zizmor |

[`.pre-commit-config.yaml`](../.pre-commit-config.yaml) lists them all. An import rule can't be switched off with a comment such as `# noqa`: move the code instead.

## Models and queries

- **Use `unscoped` only for work that must see every record,** never to show something to a user (a person or an agent).
- **Say who the code runs for:** `with user_context(user):`. Use `sudo` around as little as possible. See [The current user](../src/angee/iam/docs/current-user.md).
- **A field that changes Django's defaults writes them out in `deconstruct()`.** Otherwise the migration gets Django's default instead.
- **A signal handler gets proxies and child models as `sender` too.** Don't compare only the app or class.
- **`post_migrate` also runs for `migrate app zero`, `--database` and `flush`.** Take `using` and `apps` from its arguments, with Django's defaults for them.
- **A condition that depends on the user is an `Expression`.** It is worked out when the SQL is written, and Django copies, combines and counts it like any other.
- **`auto_now` on a field makes it read-only in the API.**

## Names

- **Django's words first:** `view`, `add`, `change` and `delete`, not `read`, `create`, `update` and `remove`.
- **`user`, not "person":** a user is a person or an agent.
- **A name says what a thing does, without its module in front.** `user_context(ann)` does, `override(ann)` doesn't.
- **`None` never means "may do everything".** Give the powerful case a name of its own that can be searched for, such as `sudo`.
- **Don't reuse a name that Python or Django already uses for something else.**

## Django's private parts

Sometimes there is no public way. Then keep it in one place, say why in a comment, and list it in the docs of the app, so that it is checked with every new version of Django.

## Checking a change

```sh
uvx prek run --all-files  # style, imports and circles
```

- **Test what you claim.** Run it before you write "needs no query" or "can't happen". Measure before you give up speed for simpler code.
- **For permissions, compare with a second, simpler way** to work out the answer, on random data. Such tests found mistakes that reading the code didn't.
- **Try both SQLite and PostgreSQL** when you touch the SQL.

## Writing docs

- **Say what is there today.** Mark what isn't built yet, in the place where somebody reads about it.
- **Show Django code, not SQL,** unless the page is about the SQL.
- **Start with an example.** Explain each word the first time.
- **Short sentences,** no history of how we got here.
