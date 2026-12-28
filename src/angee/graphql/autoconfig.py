"""Default settings. A project overrides them in its `settings.py`."""

SETTINGS = {
    "STRAWBERRY_DJANGO": {
        "FIELD_DESCRIPTION_FROM_HELP_TEXT": True,
        "TYPE_DESCRIPTION_FROM_MODEL_DOCSTRING": True,
    },
}
