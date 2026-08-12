from argparse import ArgumentParser
from collections import defaultdict
from graphlib import TopologicalSorter

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from apps.common.helpers import concrete_subclasses
from apps.common.models import AbstractChildProperty


class Command(BaseCommand):
    help = "Remove orphaned or soft deleted AbstractChildProperty objects."

    def add_arguments(self, parser: ArgumentParser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Simulate results of deletion.",
        )

    def get_subclasses(self):
        """Return models inheriting from AbstractChildProperty in topological order ."""
        ts = TopologicalSorter()
        models = sorted(concrete_subclasses(AbstractChildProperty), key=lambda c: c.__name__)
        for model in models:
            ts.add(model)
            for field in model.get_child_fields():
                child = field.related_model
                ts.add(child, model)  # child depends on parent

        # Returns parent models before children (e.g. Provenance before Spatial, Spatial before GeoLocation)
        return ts.static_order()

    @transaction.atomic
    def handle(self, *args, **options):
        dry_run: bool = options.get("dry_run")

        try:
            for model in self.get_subclasses():
                parent_names = model.get_parent_relations()
                if not parent_names:
                    continue

                # Filter by (all parents = None) or (removed != None)
                orphan_filter = Q(**{name: None for name in parent_names}) | Q(
                    removed__isnull=False
                )

                counts = defaultdict(int)
                _total, by_model = model.all_objects.filter(orphan_filter).delete()

                self.stdout.write(f"Removing orphaned {model._meta.label:24s}")

                # Print deletions including automatic deletions from on_delete=CASCADE
                for label, count in by_model.items():
                    counts[label] += count
                    self.stdout.write(f"- {label} {count}")

        finally:
            if dry_run:
                transaction.set_rollback(True)
