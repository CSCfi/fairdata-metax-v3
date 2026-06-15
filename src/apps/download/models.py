from django.db import models

from apps.common.models import TimeStampedModel
from apps.core.models.catalog_record.dataset import Dataset
from apps.users.models import MetaxUser


class Share(TimeStampedModel):
    """Metadata for per-user temporary dataset share access."""

    access_id = models.TextField(unique=True)
    user = models.ForeignKey(
        MetaxUser, on_delete=models.CASCADE, null=True, blank=True, related_name="download_shares"
    )
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name="download_shares")
    expires = models.DateTimeField()
    revoked = models.DateTimeField(null=True, blank=True)
