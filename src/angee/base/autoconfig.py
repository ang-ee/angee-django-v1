"""Default settings. A project overrides them in its `settings.py`."""

SETTINGS = {
    # Set this when a project starts: changing it changes every sqid already given out.
    "DJANGO_SQIDS_MIN_LENGTH": 8,
    "MIDDLEWARE:append": ["angee.base.middleware.current_user_middleware"],
}
