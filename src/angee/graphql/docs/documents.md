# Documents with lines

An invoice and its lines are edited and saved as one record.

## Saving

Name the lines in the resource. They get their own input, and need no resource of their own:

```python
invoices = hasura_resource(Invoice, model=models.Invoice, lines=["lines"], ...)
```

```graphql
mutation {
  update_accounting_invoices_by_pk(
    pk_columns: {id: "accounting_invoice_UkLWZg9D"}
    _set: {version: 3, lines: {data: [
      {id: "accounting_line_gbHJdmfr", quantity: 5}
      {product: "products_product_x4Tq9LmA"}
    ]}}
  ) { version total lines { id title price } }
}
```

The client sends all the lines, and the list says what happens to each:

| In the list | Result |
|---|---|
| A line with an `id` | Changed |
| A line without an `id` | Added |
| A line that is missing | Deleted |
| The order of the list | The order of the lines, kept in their `PositionField` |

Leave `lines` out to keep them as they are. Everything is saved together, or nothing is.

- **`version` is required with `lines`,** and every save raises it. So a line that someone else just added is never deleted by accident: the save is refused as outdated.
- **An `id` that isn't a line of this document is refused.**

## Errors

All lines are checked, and an error names its line, counted from 0:

```json
{"validationErrors": {"lines.1.quantity": [{"message": "Enter a number above 0.", "code": "min_value"}]}}
```

## Rules

| Rule | Where |
|---|---|
| About one line | The line's `clean()` |
| A posted invoice can't be changed | The invoice's `clean()` |
| About the whole document, such as debits equal credits | The transition that needs it, such as `post()`. A draft may be incomplete |
| A default that depends on another field, such as the product's price | The line's `clean()` |
| A total | `@computed` on the invoice. It is calculated once, after all lines are saved |

## Totals before saving

`@preview` on any mutation answers as if it were saved, and saves nothing:

```graphql
mutation @preview { update_accounting_invoices_by_pk(...) { total lines { title price } } }
```

The server does the real save, answers, and undoes it. Defaults, calculated fields and errors are therefore exactly what saving would give, also on other records, and there is no code to write.

- **Ask when the person pauses,** not on every key.
- **Ids of new lines are not real yet.** Match the answer to the form by the order of the lines.
- **Only the database is undone.** Send emails and call other systems in `transaction.on_commit()`, which a preview never reaches.
