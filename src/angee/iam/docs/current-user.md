# The current user

Every filtered query needs to know for which user it runs, a person or an agent. `angee.base.current_user` says so:

| It runs for | Set by | Sees |
|---|---|---|
| A signed-in user | [The middleware](#the-middleware) of `base`, for each request and each WebSocket | What they may view |
| An anonymous visitor | The same | Nothing |
| Anyone, inside [`sudo`](#code-without-a-request) | `with sudo():` or `@sudo` | Everything |
| Nobody said | | `objects` raises an error |

The last one is on purpose. A forgotten user must not show everything, nor quietly show nothing.

## The middleware

Two of them run for each request, and the addons add them by themselves:

1. `current_user_middleware`, in `base`, makes whoever is signed in the current user. It works without `iam` too, so `created_by` is always filled in.
2. `access_middleware`, in `iam`, reads all that decides what they may do: the rules, and their groups, roles, permissions and grants. That takes up to six small queries, and none for an anonymous visitor.

After that, a question about a whole model needs no query, for any model and any permission:

```python
user.has_perm("notes.change_note")        # may they change every note? No query
user.has_perm("notes.change_note", note)  # no query if the answer is the same for every note, otherwise one
```

A change to a user, group, role, rule or grant is seen at once, also later in the same request: the access is read again. If the change is rolled back, it is read once more. A WebSocket stays open for hours, so there it is read again for each operation.

For WebSockets, `base` has `current_user_websocket_middleware`. `angee.server.asgi` puts it around every address, so a consumer of your own has a current user too. It must be inside Channels' `AuthMiddlewareStack`, which finds out who is signed in.

A consumer of your own reads data inside a new `user_context` for each message. Otherwise it goes on with the permissions the user had when the WebSocket opened:

```python
with user_context(get_current_user()):
    notes = list(Note.objects.all())
```

Whether the account is still active is checked once a minute on an open GraphQL WebSocket. A consumer of your own has to do this itself. After you disable an account, a page that is already open can go on reading for up to a minute. Signing out closes it at once.

## Code without a request

A command, a background job, a test or `manage.py shell` says it itself:

```python
from angee.base.current_user import sudo, user_context

with user_context(user):
    send_summary(Note.objects.filter(updated_at__gte=yesterday))  # what this user may view

with sudo():
    Note.objects.filter(status="draft").count()  # every draft
```

| | Whose work it is | Do the rules apply? |
|---|---|---|
| `user_context(user)` | This user's | Yes, also inside `sudo` |
| `sudo` | Unchanged: the current user's, or nobody's | No |

Run a job that somebody started with `user_context`, so that it can't reach more than they can. Keep `sudo` for work that nobody asked for, such as a nightly clean-up, and for a step that must see every record while someone is at work. Put it around as little code as possible.

It also works on a whole function:

```python
@sudo
def is_folder_empty(self):
    return not self.folder.notes.exists()  # counts notes that this user may not view, too
```

`created_by` and `updated_by` are the current user, also inside `sudo`. They are empty when there is none. And `ann.has_perm(...)` answers for Ann everywhere: `sudo` only changes what queries return.

Django's own `dumpdata` and `changepassword` don't say it, and stop with an error. Run them from `manage.py shell`:

```python
with sudo():
    call_command("changepassword", "ann")
```

## Which function to use

| | Returns |
|---|---|
| `get_current_user()` | The user, also an anonymous one, or `None` in a `sudo` without a user. Raises if nobody said |
| `get_signed_in_user()` | The signed-in user, or `None` for everyone else |
| `in_sudo()` | Whether the rules are skipped |

Data migrations use Django's historical models, which aren't filtered and need no user.
