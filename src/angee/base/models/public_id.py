import uuid

from django.db import models

from angee.base.conf import PUBLIC_ID, PublicId
from angee.base.fields import SqidField


class PublicIdMixin(models.Model):
    """Give every row a `public_id`, the only id shown outside the system."""

    class Meta:
        abstract = True

    match PUBLIC_ID:
        case PublicId.SQID:
            id = models.BigAutoField(primary_key=True)
            public_id = SqidField()
        case PublicId.UUID7:
            id = models.BigAutoField(primary_key=True)
            public_id = models.UUIDField(unique=True, default=uuid.uuid7, editable=False)
        case PublicId.PRIMARY_KEY:
            public_id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False, db_column="id")
