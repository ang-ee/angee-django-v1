"""The user on whose behalf the current code runs."""

from contextlib import contextmanager
from contextvars import ContextVar

_current_user = ContextVar("current_user")
_caches = ContextVar("caches", default=())  # One for each block of `override` that we are in.


def get_current_user():
    """Return the current user, also an anonymous one, or None for system work. Raise if nobody said which."""
    try:
        return _current_user.get()
    except LookupError:
        raise RuntimeError("Nobody is the current user. Use `with override(user):`, or None for the system.") from None


def get_signed_in_user():
    """Return the current user, or None for anonymous visitors, for system work, and if nobody said which."""
    user = _current_user.get(None)
    return user if user is not None and user.is_authenticated else None


def cache():
    """Return a dictionary that lasts as long as the block of `override`."""
    return _caches.get()[-1] if _caches.get() else {}


def forget(key):
    """Drop what `cache()` holds under `key`, also in the blocks around this one."""
    for cache in _caches.get():
        cache.pop(key, None)


@contextmanager
def override(user):
    """Run a block of code on behalf of `user`, or of the system when it is None."""
    with _current_user.set(user), _caches.set((*_caches.get(), {})):
        yield
