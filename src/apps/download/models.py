from uuid import uuid4

from django.db import models
from django.db.models import Q

from apps.common.models import TimeStampedModel
from apps.core.models.catalog_record.dataset import Dataset
from apps.users.models import MetaxUser


class Share(TimeStampedModel):
    """Metadata for per-user temporary dataset share access."""

    id = models.UUIDField(default=uuid4, primary_key=True, editable=False)

    access_id = models.TextField(unique=True)
    access_token = models.TextField()
    user = models.ForeignKey(
        MetaxUser, on_delete=models.CASCADE, null=True, blank=True, related_name="download_shares"
    )
    dataset = models.ForeignKey(
        Dataset, on_delete=models.SET_NULL, null=True, blank=True, related_name="download_shares"
    )
    anonymous_download_session = models.TextField(db_index=True, default="")
    expires = models.DateTimeField()
    revoked = models.DateTimeField(null=True, blank=True)

    class Meta:

        # Exactly one of (user, anonymous_download_session) should be set
        constraints = [
            models.CheckConstraint(
                name="user_xor_anonymous_session",
                condition=(
                    # Either user is set AND session is empty
                    (Q(user__isnull=False) & Q(anonymous_download_session=""))
                    |
                    # OR user is null AND session is non-empty
                    (Q(user__isnull=True) & ~Q(anonymous_download_session=""))
                ),
            )
        ]
