from computedfields.models import computed
from django.db import models
from django_fsm import transition

from angee.base.choices import StateChoices, Tone
from angee.base.fields import StateField
from angee.base.models import BaseModel, VersionedMixin


class Folder(BaseModel, concrete=True):
    name = models.CharField(max_length=200)

    class Meta:
        abstract = True

    # There is no stored `note_count`: it would count notes the reader may not see, and
    # every new note would lock its folder. Queries use `annotate(note_count=Count("notes"))`.

    def __str__(self):
        return self.name


class Note(VersionedMixin, BaseModel, concrete=True):
    class Status(StateChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", Tone.SUCCESS, "Published"
        ARCHIVED = "archived", Tone.WARNING, "Archived"

    folder = models.ForeignKey("notes.Folder", models.CASCADE, null=True, blank=True, related_name="notes")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    status = StateField(choices_enum=Status, default=Status.DRAFT)

    class Meta:
        abstract = True

    def __str__(self):
        return self.title

    @computed(models.PositiveIntegerField(default=0), depends=[("self", ["body"])])
    def word_count(self):
        return len(self.body.split())

    @transition(status, source=Status.DRAFT, target=Status.PUBLISHED)
    def publish(self):
        """Show the note as finished."""

    @transition(status, source=[Status.DRAFT, Status.PUBLISHED], target=Status.ARCHIVED)
    def archive(self):
        """Put the note away."""

    @transition(status, source=Status.ARCHIVED, target=Status.DRAFT)
    def restore(self):
        """Bring an archived note back as a draft."""
