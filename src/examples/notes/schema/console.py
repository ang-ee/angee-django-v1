from typing import Self

import strawberry
import strawberry_django
from django.db.models import Count
from strawberry import auto
from strawberry_django_hasura import hasura_resource

from angee.graphql.mutations import method_mutation
from angee.graphql.types import model_type
from examples.notes import models


@model_type(models.Folder)
class Folder:
    id: auto
    parent: Self | None
    name: auto
    note_count: int = strawberry_django.field(annotate=Count("notes"))


@model_type(models.Note)
class Note:
    id: auto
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
    filterable=["id", "parent__sqid", "name"],
    sortable=["name"],
    aggregatable=[],
    writable=["parent", "name"],
    max_rows=100,
)

notes = hasura_resource(
    Note,
    model=models.Note,
    name="notes_notes",
    id_column="sqid",
    filterable=["id", "folder__sqid", "title", "body", "status", "updated_at"],
    sortable=["title", "word_count", "updated_at"],
    aggregatable=["word_count"],
    groupable=["folder__sqid", "status"],
    insertable=["folder", "title", "body"],
    updatable=["folder", "title", "body", "version"],
    max_rows=100,
)


@strawberry.type
class Query(folders.query, notes.query):
    pass


@strawberry.type
class Mutation(folders.mutation, notes.mutation):
    publish_notes_note = method_mutation(notes, models.Note.publish)
    archive_notes_note = method_mutation(notes, models.Note.archive)
    restore_notes_note = method_mutation(notes, models.Note.restore)


@strawberry.type
class Subscription(folders.query, notes.query):
    pass
