"""The user on whose behalf the current code runs, and whether the rules on what they may do apply."""

from collections.abc import Callable, Hashable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from functools import wraps
from inspect import iscoroutinefunction
from typing import Any, overload

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser

type User = AbstractBaseUser | AnonymousUser

_current_user: ContextVar[User | None] = ContextVar("current_user", default=None)
_in_sudo = ContextVar("in_sudo", default=False)
# One for each block of `user_context` that we are in.
_caches: ContextVar[tuple[dict[Hashable, Any], ...]] = ContextVar("caches", default=())


@contextmanager
def user_context(user: User) -> Iterator[None]:
    """Run a block of code on behalf of `user`, who may be anonymous. The rules apply, also inside `sudo`."""
    if user is None:
        raise ValueError("There is no user. For work that nobody asked for, use `with sudo():`.")
    with _current_user.set(user), _in_sudo.set(False), _caches.set((*_caches.get(), {})):
        yield


@overload
def sudo(function: None = None) -> AbstractContextManager[None]: ...
@overload
def sudo[F: Callable[..., Any]](function: F) -> F: ...
def sudo(function: Callable[..., Any] | None = None) -> Any:
    """Skip the rules, in a block of code: `with sudo():`, or in a function: `@sudo`. The user stays the same."""
    if function is None:
        return _without_rules()
    if not iscoroutinefunction(function):
        return _without_rules()(function)

    # Before Python 3.15, the block would end before the function begins.
    @wraps(function)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        with _without_rules():
            return await function(*args, **kwargs)

    return wrapper


@contextmanager
def _without_rules() -> Iterator[None]:
    with _in_sudo.set(True), _caches.set(_caches.get() or ({},)):
        yield


def in_sudo() -> bool:
    """Say whether the rules are skipped."""
    return _in_sudo.get()


def get_current_user() -> User | None:
    """Return the current user, also an anonymous one, or None in a `sudo` without a user. Raise if nobody said."""
    user = _current_user.get()
    if user is None and not in_sudo():
        raise RuntimeError("Nobody is the current user. Use `with user_context(user):`, or `with sudo():`.")
    return user


def get_signed_in_user() -> AbstractBaseUser | None:
    """Return the current user, or None for an anonymous visitor, and if there is no user."""
    user = _current_user.get()
    return user if user is not None and user.is_authenticated else None


def cache() -> dict[Hashable, Any]:
    """Return a dictionary that lasts as long as the block of `user_context`."""
    return _caches.get()[-1] if _caches.get() else {}


def forget(key: Hashable) -> None:
    """Drop what `cache()` holds under `key`, also in the blocks around this one."""
    for cache in _caches.get():
        cache.pop(key, None)
