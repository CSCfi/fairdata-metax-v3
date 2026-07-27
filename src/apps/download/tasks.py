import logging

import requests
from django.conf import settings
from django.utils import timezone

from apps.download.models import Share

logger = logging.getLogger(__name__)


def sync_revoke_share(share: Share):
    if not settings.DOWNLOAD_ENABLED:
            return

    url = f"{settings.DOWNLOAD_HOST}/api/revoke/{share.access_id}"
    resp = requests.post(url, headers={"Authorization": f"Bearer {settings.DOWNLOAD_SECRET}"})
    resp.raise_for_status()
    logger.info(f"Synced revocation for share {share.access_id}")
    share.delete()


def sync_all_revoked_shares():
    """Sync revoked shares to download service."""
    if not settings.DOWNLOAD_ENABLED:
        return

    now = timezone.now()
    Share.objects.filter(expires__lte=now).delete()

    shares = Share.objects.exclude(revoked=None).order_by("revoked")
    for share in shares:
        try:
            sync_revoke_share(share)
        except Exception as e:
            logger.exception(e)
