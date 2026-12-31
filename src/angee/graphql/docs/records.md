# Records of any kind

> **Proposal.** The schema does not yet offer the shared `Record` interface, `display_name` or the mutations described here.

Some things work on many models: comments, tags, sharing, trash. Each is an ability with its own GraphQL interface, and a type says which abilities it has.

## How it works

A GraphQL interface is a promise about fields. `Commentable` promises `comments`, and every type that implements it has them. That gives three things:

- **The schema lists which records have an ability,** so the client shows a comments panel exactly there.
- **A mutation can take any of them:** its argument names the interface instead of one type.
- **A field can return any of them:** `target` is a `Commentable`, and the client asks for more by type:

```graphql
comments_comments {
  body
  target {
    display_name
    ... on NotesNote { status }
    ... on NotesFolder { name }
  }
}
```

## Declaring an ability

The addon that owns the ability has a model that links to any record, a mixin and an interface:

```python
# comments/models.py
class Comment(BaseModel):
    content_type = models.ForeignKey(ContentType, models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    target = GenericForeignKey()
    body = models.TextField()


class CommentableMixin(models.Model):
    comments = GenericRelation("comments.Comment")

    class Meta:
        abstract = True
```

```python
# comments/schema/console.py
@strawberry.interface
class Commentable(Record):
    comments: list[Comment]
```

A model uses the mixin, and its type the interface:

```python
class Note(VersionedMixin, BaseModel, CommentableMixin): ...


@model_type(models.Note)
class Note(Commentable): ...
```

The client then knows which records can have comments:

```graphql
interface Record { id: ID!  display_name: String! }
interface Commentable implements Record { id: ID!  display_name: String!  comments: [CommentsComment!]! }

type NotesNote implements Commentable & Record { … }
type CommentsComment { body: String!  target: Commentable }
```

`Record` is on every type. Its `display_name` is Django's `__str__`, which is enough for a link or a list of recent activity.

## Working on any record

A mutation takes one id, and `@reference` names the interface:

```graphql
add_comment(target: ID! @reference(type: "Commentable"), body: String!): CommentsComment
```

```python
def add_comment(self, target: CommentableID, body: str) -> Comment | None:
    return models.Comment.objects.create(target=get_record(target, CommentableMixin), body=body)
```

`get_record` finds the model from the id and reads the record through its manager. A record this user may not see is not found, and one without the mixin is refused. A `target` this user may not see is `null`.

To list many targets, load them with Django's `GenericPrefetch`. That takes one query for each kind of record.

## Ids

`id` is always the public `sqid`: the app, the model and a code, such as `notes_folder_UkLWZg9D`. Django already makes the app and model unique together, so an id names one record in the whole system. The database key is never shown.

A child model shares its parent's records: a comment on a person is stored on the party, so both show it.
