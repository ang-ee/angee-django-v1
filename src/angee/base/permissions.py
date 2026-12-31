"""`@permission_required`, for the methods of a model. Without `iam`, it lets everyone call them."""

from collections.abc import Callable
from functools import wraps
from typing import Any, overload


@overload
def permission_required[F: Callable[..., Any]](permission: F) -> F: ...
@overload
def permission_required[F: Callable[..., Any]](permission: str) -> Callable[[F], F]: ...
def permission_required(permission: Any) -> Any:
    """Ask for a permission on the record at each call: the one with the method's name, or the one given.

    The method may then write any field of its record, and records that nobody may add or change directly. A
    `@transition` doesn't save the record itself, so the next `save()` may write what it changed.
    """
    if isinstance(permission, str):
        return lambda method: _with_permission(method, permission)
    return _with_permission(permission, permission.__name__)


def _with_permission(method: Callable[..., Any], permission: str) -> Callable[..., Any]:
    @wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self.checked_call(permission):
            return method(self, *args, **kwargs)

    wrapper.permission_required = permission  # type: ignore[attr-defined]  # A check of `iam` reads it.
    return wrapper
