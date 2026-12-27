"""Default settings. A project overrides them in its `settings.py`."""

SETTINGS = {
    # Set the two id settings when a project starts: they decide the id columns and the ids already given out.
    "ANGEE_PUBLIC_ID": "sqid",
    "DJANGO_SQIDS_MIN_LENGTH": 8,
    "MIDDLEWARE:append": ["angee.base.middleware.current_user_middleware"],
}
