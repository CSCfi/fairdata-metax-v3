import logging
from typing import ClassVar

from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Create or update appsupport group with view access to most models in admin."""

    excluded_view_permissions: ClassVar = ["view_authtoken", "view_token"]
    change_permissions: ClassVar = [
        "change_adminorganization",
        "change_datacatalog",
        "change_dataset",
        "change_v2syncstatus",
    ]

    def handle(self, *args, **options):
        with transaction.atomic():
            view_permissions = Permission.objects.filter(codename__startswith="view_").exclude(
                codename__in=self.excluded_view_permissions
            )
            change_permissions = Permission.objects.filter(codename__in=self.change_permissions)
            missing = set(self.change_permissions) - set(
                change_permissions.values_list("codename", flat=True)
            )
            assert not missing, f"Permissions not found: {', '.join(missing)}"
            group, _created = Group.objects.get_or_create(name="appsupport")
            group.permissions.set(view_permissions | change_permissions)
