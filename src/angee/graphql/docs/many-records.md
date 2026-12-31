# Changing many records

An addon writes a mutation for one record. A client can call it several times in one request.

| Selected | How |
|---|---|
| One record | The mutation |
| Some records, up to about 100 | The mutation once per record, in one request |
| Everything that matches a filter | Proposed background mutation |

## Some records

Give each call its own name:

```graphql
mutation {
  r0: publish_notes_note(id: "notes_note_UkLWZg9D", version: 3) { id status }
  r1: publish_notes_note(id: "notes_note_gbHJdmfr", version: 0) { id status }
}
```

Each succeeds or fails alone. A refused one is `null`, and its error has its name in `path`: `["r1"]`. With [`@preview`](documents.md#totals-before-saving), the answer says which ones would be refused.

## Everything that matches

**Proposal.** Resources could offer a `run_for_…` mutation. It isn't in the schema yet.

```graphql
mutation {
  run_for_notes_notes(
    where: {folder: {id: {_eq: "notes_folder_UkLWZg9D"}}}
    mutation: "mutation($id: ID!, $version: Int!) { publish_notes_note(id: $id, version: $version) { id } }"
  ) { id total }
}
```

- **The list is fixed at the start.** Records that stop matching halfway are still changed, and new ones are left alone.
- **It runs as the user who started it,** with the same rules as when they change one record.
- **The answer is a record** with `total`, `done` and the refused records with their reasons. Follow it with a [live query](live-updates.md).
- **It can be stopped.** What is done stays done.
- **`@preview` isn't available here.** Count with the resource's `_aggregate` first; `@transition` says which statuses allow the change.

## One change to many records

Paying five invoices with one payment is one change, not five. Write a mutation that takes `ids`, or a `where`, and that changes all or nothing.
