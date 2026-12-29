from collections.abc import Sequence
from typing import Any

from django.apps import AppConfig
from django.core.checks import CheckMessage, Error
from django.core.exceptions import ValidationError

from angee.iam import zed
from angee.iam.management import shipped_rules


def check_rule_files(app_configs: Sequence[AppConfig] | None, **kwargs: Any) -> list[CheckMessage]:
    """Find mistakes in `permissions.zed` before `migrate` changes anything."""
    try:
        zed.validate_policy(zed.read_policy(shipped_rules().items()))
    except ValidationError as error:
        return [Error(message, id="iam.E001") for message in error.messages]
    return []
