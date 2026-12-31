# Live updates

Any query of a resource can be live, as in [Hasura](https://hasura.io/docs/2.0/subscriptions/postgres/livequery/index/). Offer it next to `Query`:

```python
@strawberry.type
class Subscription(folders.query, notes.query):
    pass
```

A page writes `subscription` instead of `query`:

```graphql
subscription {
  notes_folders(order_by: [{name: asc}], limit: 50) { id name note_count }
}
```

It receives the answer at once, and the whole new answer each time it changes, at most once a second. That includes whatever the answer is made of: a new note changes `note_count`, and a renamed folder changes every note that shows its name.

- **The query runs again** when a table it read was written, as the user who asked. So the ORM applies their permissions every time. A permission given or taken away counts at once.
- **Ask only for what is on the screen.** Every change reads all of it again, for each open page.
- **Every write counts,** also `update()`, `bulk_create()` and those of a background worker, once it is final. Raw SQL doesn't.
- **A page that shows one record live** passes its query to refine as `meta.gqlQuery`. With `meta.fields`, `@refinedev/hasura` 7.0.1 always sends the id as a `uuid`, so no update arrives, and no error is shown.
- **Signing out closes the connection.** An expired session or a disabled account does within a minute.

For events rather than a result, such as the words of a chat answer, write an ordinary [`@strawberry.subscription`](https://strawberry.rocks/docs/general/subscriptions). It may stay open for hours, so read data inside `with user_context(get_current_user()):` each time. Otherwise it goes on with the permissions the user had when it began.

Notifications follow the transaction on the database that was written. Rolling back a savepoint discards its notifications. When upgrading Django, check `run_on_commit` and `savepoint_ids`. We use them to send one message for consecutive writes that commit together, including bulk deletes.

## Running it

`uvicorn angee.server.asgi:application` answers HTTP and WebSockets, both at the address of each [schema](schemas.md).

With more than one process, or a background worker, tell them about each other's writes through Redis, and share database connections in a [pool](https://docs.djangoproject.com/en/stable/ref/databases/#connection-pool):

```python
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": ["redis://localhost:6379"], "capacity": 1000},
    },
}
DATABASES = {"default": {..., "OPTIONS": {"pool": {"max_size": 20}}}}
```

They need `channels_redis` and `psycopg[pool]`. `capacity` is how many messages may wait for one page: more than that at once are lost, and the page catches up within ten minutes.
