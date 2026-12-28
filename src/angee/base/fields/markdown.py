from django.db import models


class MarkdownField(models.TextField):
    """Text written in Markdown."""

    widget = "markdown"
