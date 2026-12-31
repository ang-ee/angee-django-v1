# angee.provenance

Who did what, and whether it was done already.

> **Proposal.** The draft `@idempotent` directive below is absent from the exported schemas. Its key store still needs an access policy for projects with IAM.
>
> - Let an addon bring its own directives and extensions to a [schema](../graphql/docs/schemas.md). Then this one adds `idempotent` and `IdempotentExtension`, and `graphql` knows nothing about it.
> - Separate the rule from GraphQL, so that a model, a webhook or a background job can also do something only once.
> - Decide how the history of a record is kept, and whether a key belongs to it.

## Sent twice

A second click, or a connection that breaks before the answer arrives, must not create a second invoice. The client makes a key for what it is about to do, and sends the same key when it tries again:

```graphql
mutation ($key: UUID!) {
  insert_notes_notes_one(object: {title: "Shopping"}) @idempotent(key: $key) { id title }
}
```

The first request does it. Every other one with the same key changes nothing and answers with the record as it is now, or `null` if it is gone.

- **A key is a UUID,** such as `crypto.randomUUID()` in the browser. Make a new one for each form that opens, not for each click.
- **A failed mutation doesn't use up its key,** so a corrected form can be sent with the same one.
- **The same key with other values** or on another mutation is refused.
- **It works on every mutation that answers with a record,** for users who are signed in. Keys of different users have nothing to do with each other.
- **Keys last 24 hours.** `IdempotencyKey` holds a hash of the values, not the values.
