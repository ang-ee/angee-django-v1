# Errors

A refusal is a GraphQL error with a code. Raise Django's own exception:

| Raise | Code |
|---|---|
| `ValidationError` | `VALIDATION`, with `validationErrors` for each field and `formErrors`. Each has a `message` and Django's `code` |
| `PermissionDenied` | `PERMISSION_DENIED` |
| `ObjectDoesNotExist` | `NOT_FOUND`. A model's own `DoesNotExist` always reads "This doesn't exist." |
| `ConcurrentUpdate` | `STALE_REVISION` |
| `TransitionNotAllowed` | `BAD_USER_INPUT` |
| `ProtectedError`, `RestrictedError` | `BAD_USER_INPUT`: other records still use this one |
| Anything else | `INTERNAL`: logged, and its details hidden from the client |

A `GraphQLError` of your own counts as "anything else", unless it has a code in `extensions`.

A method that refuses says why: `raise ValidationError("Add a title first.", code="no_title")`. `TransitionNotAllowed` only says that the status doesn't allow it.
