"""The user on whose behalf the current code runs."""

from contextlib import contextmanager
from contextvars import ContextVar

_current_user = ContextVar("current_user", default=None)


def get_current_user():
    """Return the current user, or None for anonymous visitors and system work."""
    user = _current_user.get()
    return user if user is not None and user.is_authenticated else None


@contextmanager
def override(user):
    """Run a block of code on behalf of `user`."""
    token = _current_user.set(user)
    try:
        yield
    finally:
        _current_user.reset(token)
