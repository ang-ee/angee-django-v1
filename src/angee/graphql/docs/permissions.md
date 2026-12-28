# Permissions

This addon knows nothing about permissions. Django's ORM applies them, so every queryset already holds only what this person may see, and a refused change raises `PermissionDenied`.

Besides the record's status, the client needs two things to show the right controls:

- **This person's general rights,** such as creating notes, come from `iam` in one query, with a subscription for changes.
- **Whether a record is read-only** for them is `read_only` on the record, an ordinary field that the queryset annotates.

Both only decide what is displayed. The ORM checks every change again.
