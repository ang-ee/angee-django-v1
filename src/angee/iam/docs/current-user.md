# The current user

Every filtered query needs to know for whom it runs. `angee.base.current_user` says so:

| It runs for | Set by | Sees |
|---|---|---|
| A signed-in user | [The middleware](#the-middleware) of `base`, for each request, and the WebSocket | What they may view |
| An anonymous visitor | The same | What a rule allows without a user: nothing, for now |
| The system | `override(None)` | Everything |
| Nobody said | | `objects` raises an error |

The last one is on purpose. A forgotten user must not show everything, nor quietly show nothing.

## The middleware

Two of them run for each request, and the addons add them by themselves:

1. `current_user_middleware`, in `base`, makes whoever is signed in the current user. It works without `iam` too, so `created_by` is always filled in.
2. `access_middleware`, in `iam`, reads all that decides what they may do: the rules, and their groups, roles, permissions and grants. That takes up to six small queries, or one for an anonymous visitor.

After that, a question about a whole model needs no query, for any model and any permission:

```python
user.has_perm("notes.change_note")        # may they change every note? No query
user.has_perm("notes.change_note", note)  # no query if the answer is the same for every note, otherwise one
```

A change to a user, group, role, rule or grant is seen at once, also later in the same request: the access is read again. If the change is rolled back, it is read once more. A WebSocket stays open for hours, so there it is read again for each operation.

Whether the account is still active is checked once a minute on an open WebSocket. After you disable an account, a page that is already open can go on reading for up to a minute. Signing out closes it at once.

## Code without a request

A command, a background job, a test or `manage.py shell` says it itself:

```python
from angee.base.current_user import override

with override(user):
    send_summary(Note.objects.filter(updated_at__gte=yesterday))  # what this person may view

with override(None):
    Note.objects.filter(status="draft").count()  # every draft
```

Run a job that somebody started as that person, so that it can't reach more than they can. Keep `override(None)` for work that belongs to nobody, such as a nightly clean-up, and around as little code as possible.

It also decides who is recorded: `created_by` and `updated_by` are the current user, and empty for the system.

Django's own `dumpdata` and `changepassword` don't say it, and stop with an error. Run them from `manage.py shell`:

```python
with override(None):
    call_command("changepassword", "ann")
```

## Which function to use

| | Returns |
|---|---|
| `get_current_user()` | The user, also an anonymous one, or `None` for the system. Raises if nobody said |
| `get_signed_in_user()` | The signed-in user, or `None` for everyone else |

Data migrations use Django's historical models, which aren't filtered and need no user.
