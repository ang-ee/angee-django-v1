# Permissions

This addon knows nothing about permissions. [`iam`](../../iam/README.md) adds them to Django's ORM, so every queryset already holds only what this user may view, and every change is checked. A refused one raises `PermissionDenied`, which the client gets as an [error](errors.md) with the code `PERMISSION_DENIED`.

**Not built yet:** besides the record's status, the client will get two things to show the right controls:

- **This user's general rights,** such as creating notes, come from `iam` in one query, with a subscription for changes.
- **Whether a record is read-only** for them is `read_only` on the record, an ordinary field that the queryset annotates.

Both only decide what is displayed. The ORM checks every change itself.
