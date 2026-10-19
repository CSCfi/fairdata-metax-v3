import logging
from typing import ClassVar

from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Create or update appsupport group with view access to most models in admin."""

    # The appsupport group can view all models except the ones listed here.
    excluded_view_permissions: ClassVar = [
        "view_authtoken",
        "view_tokenproxy",
        "view_token",
        "view_logentry",
    ]

    # The appsupport group can edit only models listed here.
    change_permissions: ClassVar = [
        "change_adminorganization",
        "change_datacatalog",
        "change_dataset",
        "change_file",
        "change_v2syncstatus",
    ]

    def handle(self, *args, **options):
        with transaction.atomic():
            # Check that all specified permission codes exist
            all_permission_codes = set(Permission.objects.values_list("codename", flat=True))
            missing = (
                set(self.change_permissions) | set(self.excluded_view_permissions)
            ) - all_permission_codes
            assert not missing, f"Permissions not found: {', '.join(missing)}"

            # Create group, add permissions to group
            view_permissions = Permission.objects.filter(codename__startswith="view_").exclude(
                codename__in=self.excluded_view_permissions
            )
            change_permissions = Permission.objects.filter(codename__in=self.change_permissions)
            group, _created = Group.objects.get_or_create(name="appsupport")
            group.permissions.set(view_permissions | change_permissions)
