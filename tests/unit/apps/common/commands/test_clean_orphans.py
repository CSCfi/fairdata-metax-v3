from io import StringIO

import pytest
from django.core.management import call_command

from apps.core import factories
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.models.concepts import Spatial
from apps.core.models.provenance import Provenance


@pytest.mark.django_db
def test_clean_orphans():
    dataset = factories.PublishedDatasetFactory()

    dataset.spatial.set([factories.SpatialFactory()])
    factories.ProvenanceFactory(dataset=dataset, spatial=factories.SpatialFactory()),

    factories.SpatialFactory()
    factories.SpatialFactory()
    factories.ProvenanceFactory(dataset=None, spatial=factories.SpatialFactory())

    assert Spatial.objects.count() == 5
    assert Provenance.objects.count() == 2

    # Dry run should output deletions but not commit anything
    out = StringIO()
    call_command("clean_orphans", stdout=out, dry_run=True)
    assert Spatial.objects.count() == 5
    assert Provenance.objects.count() == 2

    output = out.getvalue()

    assert "core.Provenance 1" in output
    assert "core.Spatial 3" in output
    assert "core.GeoLocation 3" in output

    # Normal run should have identical output but also commit the changes
    out2 = StringIO()
    call_command("clean_orphans", stdout=out2, dry_run=False)
    assert Spatial.objects.count() == 2
    assert Provenance.objects.count() == 1
    assert out2.getvalue() == output

    # Hard delete dataset using queryset method. Won't clear orphans automatically
    # but on_delete=CASCADE will delete the directly linked spatial and provenance objects
    Dataset.all_objects.filter(id=dataset.id).delete()
    assert Spatial.objects.count() == 1
    assert Provenance.objects.count() == 0

    # Provenance.Spatial was not cleared automatically
    call_command("clean_orphans", dry_run=False)
    assert Spatial.objects.count() == 0
    assert Provenance.objects.count() == 0
