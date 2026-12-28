"""Default settings. A project overrides them in its `settings.py`."""

SETTINGS = {
    # For one process. A project with several needs `channels_redis`.
    "CHANNEL_LAYERS": {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
    "STRAWBERRY_DJANGO": {
        "FIELD_DESCRIPTION_FROM_HELP_TEXT": True,
        "TYPE_DESCRIPTION_FROM_MODEL_DOCSTRING": True,
    },
}
