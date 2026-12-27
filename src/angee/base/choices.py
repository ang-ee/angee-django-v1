from django.db import models


class Tone(models.TextChoices):
    """What a state means to the reader. The theme picks the color."""

    NEUTRAL = "neutral", "Neutral"
    INFO = "info", "Info"
    SUCCESS = "success", "Success"
    WARNING = "warning", "Warning"
    DANGER = "danger", "Danger"


class StateChoices(models.TextChoices):
    """`TextChoices` whose members have a `tone`, neutral unless given.

    Declare a member as `value, label` or `value, tone, label`.
    """

    def __new__(cls, value, tone=Tone.NEUTRAL):
        member = str.__new__(cls, value)
        member._value_ = value
        member.tone = Tone(tone)
        return member
