import strawberry
import strawberry_django
from django.apps import apps
from django.db.models import Count
from strawberry import Info, auto
from strawberry_django.optimizer import optimize
from strawberry_django_hasura import hasura_resource

models = apps.get_app_config("notes").models_module

strawberry.enum(models.Note.Status, name="NotesNoteStatus")


@strawberry_django.type(models.Folder, name="NotesFolder")
class Folder:
    id: strawberry.ID = strawberry_django.field(field_name="sqid")
    name: auto
    note_count: int = strawberry_django.field(annotate=Count("notes"))


@strawberry_django.type(models.Note, name="NotesNote")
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
    name="notes_folders",
    id_column="sqid",
    filterable=["id", "name"],
    sortable=["name"],
    aggregatable=[],
    writable=["name"],
    max_rows=100,
)

notes = hasura_resource(
    Note,
    model=models.Note,
    name="notes_notes",
    id_column="sqid",
    filterable=["id", "folder__sqid", "title", "status", "updated_at"],
    sortable=["title", "word_count", "updated_at"],
    aggregatable=["word_count"],
    groupable=["folder__sqid", "status"],
    insertable=["folder", "title", "body"],
    updatable=["folder", "title", "body", "version"],
    max_rows=100,
)


def change(info, id, transition):
    rows = notes.row_by_id(info, id)
    note = rows.get()
    transition(note)
    note.save()
    return optimize(rows.all(), info).first()


@strawberry.type
class Query(folders.query, notes.query):
    pass


@strawberry.type
class Mutation(folders.mutation, notes.mutation):
    @strawberry.mutation
    def publish_notes_note(self, info: Info, id: strawberry.ID) -> Note | None:
        return change(info, id, models.Note.publish)

    @strawberry.mutation
    def archive_notes_note(self, info: Info, id: strawberry.ID) -> Note | None:
        return change(info, id, models.Note.archive)

    @strawberry.mutation
    def restore_notes_note(self, info: Info, id: strawberry.ID) -> Note | None:
        return change(info, id, models.Note.restore)
