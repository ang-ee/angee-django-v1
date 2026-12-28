import strawberry
import strawberry_django
from django.db.models import Count
from strawberry import auto
from strawberry_django_hasura import hasura_resource

from angee.graphql.write_backend import ModelWriteBackend
from examples.notes import models

strawberry.enum(models.Note.Status, name="NoteStatus")


@strawberry_django.type(models.Folder)
class Folder:
    id: strawberry.ID = strawberry_django.field(field_name="sqid")
    name: auto
    note_count: int = strawberry_django.field(annotate=Count("notes"))


@strawberry_django.type(models.Note)
class Note:
    id: strawberry.ID = strawberry_django.field(field_name="sqid")
    folder: Folder | None
    title: auto
    body: auto
    status: auto
    word_count: auto
    version: auto
    created_at: auto
    updated_at: auto


folders = hasura_resource(
    Folder,
    model=models.Folder,
    name="folders",
    id_column="sqid",
    filterable=["id", "name"],
    sortable=["name"],
    aggregatable=[],
    writable=["name"],
    max_rows=100,
    get_queryset=lambda info: models.Folder.objects.all(),
    write_backend=ModelWriteBackend(models.Folder),
)

notes = hasura_resource(
    Note,
    model=models.Note,
    name="notes",
    id_column="sqid",
    filterable=["id", "folder__sqid", "title", "status", "updated_at"],
    sortable=["title", "word_count", "updated_at"],
    aggregatable=["word_count"],
    groupable=["folder__sqid", "status"],
    insertable=["folder", "title", "body"],
    updatable=["folder", "title", "body", "version"],
    max_rows=100,
    get_queryset=lambda info: models.Note.objects.all(),
    write_backend=ModelWriteBackend(models.Note),
)


def change(sqid, transition):
    note = models.Note.objects.get(sqid=sqid)
    transition(note)
    note.save()
    return note


@strawberry.type
class Query(folders.query, notes.query):
    pass


@strawberry.type
class Mutation(folders.mutation, notes.mutation):
    @strawberry.mutation
    def publish_note(self, id: strawberry.ID) -> Note:
        return change(id, models.Note.publish)

    @strawberry.mutation
    def archive_note(self, id: strawberry.ID) -> Note:
        return change(id, models.Note.archive)

    @strawberry.mutation
    def restore_note(self, id: strawberry.ID) -> Note:
        return change(id, models.Note.restore)
