import logging
from uuid import UUID

from django.db.models import Prefetch, Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from apps.common.tasks import run_task
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.permissions import DatasetAccessPolicy
from apps.core.signals import dataset_updated
from apps.download.models import Share
from apps.download.tasks import sync_all_revoked_shares
from apps.rems.events import Event
from apps.rems.rems_service import REMSService
from apps.rems.signals import entitlement_ended
from apps.users.models import AnonymousMetaxUser, MetaxUser

logger = logging.getLogger(__name__)


def check_user_share_revocations(user: MetaxUser | None, shares: list[Share]) -> list[UUID]:
    """Check if user shares should be revoked, return ids of Shares to revoke."""
    access_policy = DatasetAccessPolicy()
    revoked: list[UUID] = []
    if not user:
        user = AnonymousMetaxUser()

    for share in shares:
        if not access_policy.query_object_permission(
            user=user, object=share.dataset, action="<op:download>"
        ):
            revoked.append(share.id)  # User no longer has data access, share should be revoked
    return revoked


@receiver(entitlement_ended)
def handle_entitlement_ended(sender, application: dict, event: Event, **kwargs):
    """REMS entitlement has ended, check if download shares need to be revoked."""
    service = REMSService()
    dataset = service.get_application_dataset(application)
    if not dataset:
        return

    applicant_username = application["application/applicant"]["userid"]
    user = MetaxUser.objects.filter(username=applicant_username).first()
    if not user:
        return

    now = timezone.now()
    shares = user.download_shares.filter(
        expires__gt=now, revoked=None, dataset=dataset
    ).prefetch_related(
        Prefetch(
            "dataset",
            queryset=Dataset.all_objects.prefetch_related(*Dataset.permissions_prefetch_fields),
        )
    )

    revoked = check_user_share_revocations(user, shares)
    if revoked:
        Share.objects.filter(id__in=revoked).update(revoked=now)
        run_task(sync_all_revoked_shares)


@receiver(dataset_updated)
def handle_dataset_updated(sender, instance: Dataset, **kwargs):
    """Dataset has been updated, check if download shares need to be revoked."""
    access_changed = bool(instance.deprecated)
    if rights := instance.access_rights:
        if (rights.previous_access_type_id != rights.access_type_id) or (
            rights.previous_available != rights.available
        ):
            access_changed = True

    if not access_changed:
        return

    # Access rights changed, check all active shares for dataset
    now = timezone.now()
    revoked = []
    shares = instance.download_shares.filter(expires__gt=now, revoked=None)
    for share in shares:
        revoked.extend(check_user_share_revocations(share.user, [share]))

    if revoked:
        Share.objects.filter(id__in=revoked).update(revoked=now)
        run_task(sync_all_revoked_shares)


@receiver(post_delete, sender=Dataset)
def handle_dataset_deleted(sender, instance: Dataset, soft=False, **kwargs):
    # Revoke shares matching deleted dataset or with missing dataset
    # (hard delete will cause Share.dataset to become null)
    if Share.objects.filter(Q(dataset=instance) | Q(dataset=None)).update(revoked=timezone.now()):
        run_task(sync_all_revoked_shares)


@receiver(post_save, sender=MetaxUser)
def handle_user_deactivated(sender, instance: MetaxUser, **kwargs):
    """If user is deactivated, revoke all shares."""
    if instance.is_active:
        return

    now = timezone.now()
    shares = instance.download_shares.filter(expires__gt=now, revoked=None)
    if shares.update(revoked=now):
        run_task(sync_all_revoked_shares)
