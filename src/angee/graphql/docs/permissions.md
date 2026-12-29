# Permissions

This addon knows nothing about permissions. [`iam`](../../iam/README.md) adds them to Django's ORM, so every queryset already holds only what this person may view.

**Not built yet:** a refused change will raise `PermissionDenied`. Besides the record's status, the client will get two things to show the right controls:

- **This person's general rights,** such as creating notes, come from `iam` in one query, with a subscription for changes.
- **Whether a record is read-only** for them is `read_only` on the record, an ordinary field that the queryset annotates.

Both only decide what is displayed. The ORM will check every change itself.
