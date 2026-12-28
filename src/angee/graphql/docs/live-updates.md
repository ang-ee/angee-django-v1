# Live updates

`live=True` adds a subscription that tells open pages which records changed:

```graphql
subscription {
  notes_notes_changed {
    changes { id change note { title status } }
  }
}
```

- **`change`** is `CREATED`, `UPDATED` or `DELETED`, and is sent once the save is final.
- **`note`** is optional. It is read for each person, so the ORM applies their permissions, with only the fields the page asks for. It is `null` when the note is deleted or this person may no longer see it, so the page removes the row.
- **Only ids travel between servers,** never the contents.
- **A bulk change is one message** with all its ids. `update()`, `bulk_update()` and `bulk_create()` announce their changes too.
- **A page updates an edited row in place.** It loads its list again, at most once a second, when rows may have been added or moved, or totals may have changed.
- **Nobody receives the id** of a record they could never see.

Messages travel through Django Channels.
