from typing import Self

from django.db import models


class Tone(models.TextChoices):
    """What a state means to the reader. The theme picks the color."""

    NEUTRAL = "neutral"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    DANGER = "danger"


class StateChoices(models.TextChoices):
    """`TextChoices` whose members have a `tone`, neutral unless given.

    Declare a member as `value, label` or `value, tone, label`.
    """

    tone: Tone

    def __new__(cls, value: str, tone: str = Tone.NEUTRAL) -> Self:
        member = str.__new__(cls, value)
        member._value_ = value
        member.tone = Tone(tone)
        return member
