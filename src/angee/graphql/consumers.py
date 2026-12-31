import asyncio
import logging
from functools import partial
from typing import Any

from asgiref.sync import async_to_sync
from channels.auth import get_user
from channels.layers import get_channel_layer
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.signals import user_logged_out
from django.db import transaction
from django.dispatch import receiver
from strawberry.channels import GraphQLWSConsumer

from angee.base import current_user

logger = logging.getLogger(__name__)


class GraphQLConsumer(GraphQLWSConsumer):
    """Answers GraphQL on a WebSocket, for as long as the user who opened it is signed in."""

    checking: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        await super().connect()
        if self.scope["user"].is_authenticated:
            self.checking = asyncio.create_task(self.check_user())

    async def disconnect(self, code: int) -> None:
        if self.checking:
            self.checking.cancel()
        await super().disconnect(code)

    async def check_user(self) -> None:
        """Close when the user signs out, and when a check each minute finds no session or a disabled account."""
        try:
            while await self.stays_signed_in():
                pass
        except Exception:
            logger.exception("Could not check who is signed in")
        await self.close()

    async def stays_signed_in(self) -> bool:
        user, session = self.scope["user"], self.scope["session"]
        async with self.listen_to_channel("signed_out", timeout=60, groups=[user_group(user)]) as messages:
            async for _ in messages:
                return False
        fresh = await get_user({"session": session.__class__(session.session_key)})
        if fresh != user:
            return False
        user._wrapped = fresh  # As Channels sets it. The old one remembers permissions that may have changed.
        return True


def user_group(user: current_user.User) -> str:
    return f"user_{user.pk}"


@receiver(user_logged_out)
def on_signed_out(user: AbstractBaseUser | None, **kwargs: Any) -> None:
    if user:
        send = async_to_sync(get_channel_layer().group_send)
        transaction.on_commit(partial(send, user_group(user), {"type": "signed_out"}), robust=True)
