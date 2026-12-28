# Documents with lines

An invoice and its lines are edited and saved as one record.

## Saving

Name the lines in the resource, with the fields a client may write. They need no resource of their own:

```python
invoices = hasura_resource(
    Invoice,
    model=models.Invoice,
    updatable=["customer", "version"],
    lines={"lines": ["product", "title", "quantity", "price"]},
    ...
)
```

The order of the lines is Django's own [`order_with_respect_to`](https://docs.djangoproject.com/en/stable/ref/models/options/#order-with-respect-to):

```python
class Line(BaseModel):
    invoice = models.ForeignKey("accounting.Invoice", models.CASCADE, related_name="lines")

    class Meta:
        order_with_respect_to = "invoice"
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
| The order of the list | The order of the lines |

Leave `lines` out to keep them as they are. Everything is saved together, or nothing is. A line that didn't change isn't saved again.

- **Give the document `VersionedMixin`.** Its `version` is then required, and every save raises it. So a line that someone else just added is never deleted by accident: the save is refused as outdated.
- **An `id` that isn't a line of this document is refused.**
- **Lines this person can't see** are neither changed nor deleted.

## Errors

The document and all lines are checked together. An error names its line, counted from 0, and has no field when it is about the whole line (`lines.1`):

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
| A total | `@computed` on the invoice. It is up to date as soon as the lines are saved |

## Totals before saving

`@preview` on any mutation answers as if it were saved, and saves nothing:

```graphql
mutation @preview { update_accounting_invoices_by_pk(...) { total lines { title price } } }
```

The server does the real save, answers, and undoes it. Defaults, calculated fields and errors are therefore exactly what saving would give, also on other records, and there is no code to write.

- **Ask when the person pauses,** not on every key.
- **Ids of new lines are not real yet.** Match the answer to the form by the order of the lines.
- **Only the database is undone.** Send emails and call other systems in `transaction.on_commit()`, which a preview never reaches.
