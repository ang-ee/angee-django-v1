from computedfields.models import computed
from django.db import models
from django_fsm import transition

from angee.base.choices import StateChoices, Tone
from angee.base.fields import MarkdownField, StateField
from angee.base.models import BaseModel, VersionedMixin
from angee.base.permissions import permission_required
from angee.tree.models import TreeMixin


class Folder(TreeMixin, BaseModel):
    """A place to keep notes together. It can lie in another folder."""

    name = models.CharField(max_length=200)

    class Meta:
        ordering = ["name"]
        icon = "folder"

    # There is no stored `note_count`: it would count notes the reader may not see, and
    # every new note would lock its folder. Queries use `annotate(note_count=Count("notes"))`.

    def __str__(self) -> str:
        return self.name


class Note(VersionedMixin, BaseModel):
    """A note, kept in a folder."""

    class Status(StateChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", Tone.SUCCESS, "Published"
        ARCHIVED = "archived", Tone.WARNING, "Archived"

    folder = models.ForeignKey("notes.Folder", models.CASCADE, null=True, blank=True, related_name="notes")
    title = models.CharField(max_length=200, help_text="Shown in lists and links.")
    body = MarkdownField("text", blank=True)
    status = StateField(choices_enum=Status, default=Status.DRAFT)

    class Meta:
        ordering = ["-updated_at"]
        icon = "note"
        search_fields = ["title", "body"]

    def __str__(self) -> str:
        return self.title

    @computed(models.PositiveIntegerField(default=0), depends=[("self", ["body"])])
    def word_count(self) -> int:
        return len(self.body.split())

    @permission_required
    @transition(status, source=Status.DRAFT, target=Status.PUBLISHED)
    def publish(self) -> None:
        """Show the note as finished."""

    @transition(status, source=[Status.DRAFT, Status.PUBLISHED], target=Status.ARCHIVED)
    def archive(self) -> None:
        """Put the note away."""

    @transition(status, source=Status.ARCHIVED, target=Status.DRAFT)
    def restore(self) -> None:
        """Bring an archived note back as a draft."""
