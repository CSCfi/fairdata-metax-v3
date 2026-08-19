import pytest

from apps.common.models import AbstractChildProperty, AbstractParent
from apps.core.factories import DatasetActorFactory
from apps.core.models.access_rights import AccessRights
from apps.core.models.catalog_record.dataset import Dataset

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


def test_create_dataset_with_foreign_keys(dataset_with_foreign_keys):
    assert dataset_with_foreign_keys.id is not None


def test_delete_dataset_with_foreign_keys_soft(dataset_with_foreign_keys):
    data_catalog = dataset_with_foreign_keys.data_catalog
    access_rights = dataset_with_foreign_keys.access_rights
    language = dataset_with_foreign_keys.language.first()
    field_of_science = dataset_with_foreign_keys.field_of_science.first()
    theme = dataset_with_foreign_keys.theme.first()

    dataset_with_foreign_keys.delete()
    assert dataset_with_foreign_keys.removed
    assert access_rights.dataset

    assert not data_catalog.datasets.filter(id=dataset_with_foreign_keys.id).exists()
    assert not language.datasets.filter(id=dataset_with_foreign_keys.id).exists()
    assert not field_of_science.datasets.filter(id=dataset_with_foreign_keys.id).exists()
    assert not theme.datasets.filter(id=dataset_with_foreign_keys.id).exists()


def test_delete_dataset_with_foreign_keys_hard(dataset_with_foreign_keys):
    dataset_with_foreign_keys.delete(soft=False)
    assert not Dataset.all_objects.exists()
    assert not AccessRights.all_objects.exists()


@pytest.mark.creates_orphans
def test_create_dataset_actor():
    actor = DatasetActorFactory()
    assert actor.id is not None


def collect_property_paths(model: AbstractParent | AbstractChildProperty, path: str) -> list:
    paths = []
    for field in model.get_child_fields():
        paths.append(f"{path}.{field.name}")
        paths.extend(collect_property_paths(field.related_model, f"{path}.{field.name}"))

    return sorted(paths)


def test_check_dataset_child_properties():
    """Check that Datset has correct AbstractChildProperty relations."""

    # The listed AbstractChildProperty objects are deleted when
    # the dataset is hard deleted or the property is removed from the dataset.
    paths = collect_property_paths(Dataset, path="dataset")
    assert paths == [
        "dataset.access_rights",
        "dataset.access_rights.license",
        "dataset.actors",
        "dataset.other_identifiers",
        "dataset.projects",
        "dataset.projects.funding",
        "dataset.projects.funding.funder",
        "dataset.provenance",
        "dataset.provenance.is_associated_with",
        "dataset.provenance.spatial",
        "dataset.provenance.spatial.geolocations",
        "dataset.provenance.temporal",
        "dataset.provenance.used_entity",
        "dataset.provenance.variables",
        "dataset.ready_for_pas",
        "dataset.relation",
        "dataset.relation.entity",
        "dataset.remote_resources",
        "dataset.spatial",
        "dataset.spatial.geolocations",
        "dataset.temporal",
    ]
