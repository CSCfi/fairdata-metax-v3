import pytest
from django.urls import reverse

from apps.actors.factories import OrganizationFactory, PersonFactory
from apps.core.factories import DatasetActorFactory, DatasetFactory

pytestmark = [
    pytest.mark.django_db,
]


def test_person_actor_linked_datasets_shown_in_admin(admin_client):
    """Actor and Person pages show the linked dataset; Organization page does not.

    OrganizationAdmin.linked_datasets filters person__isnull=True, so datasets linked
    via a person actor are not shown on the organization page.
    """
    org = OrganizationFactory()
    person = PersonFactory()
    dataset = DatasetFactory(title={"en": "Test Dataset"})
    da = DatasetActorFactory(
        dataset=dataset,
        organization=org,
        person=person,
        roles=["creator", "publisher"],
    )

    actor_url = reverse("admin:actors_actor_change", args=[da.pk])
    person_url = reverse("admin:actors_person_change", args=[person.pk])
    org_url = reverse("admin:actors_organization_change", args=[org.pk])

    for url in [actor_url, person_url]:
        res = admin_client.get(url)
        assert res.status_code == 200, f"Admin page {url} returned {res.status_code}"
        content = res.content.decode()
        assert "Test Dataset" in content, f"Dataset title missing from {url}"
        assert "Creator" in content, f"Role 'Creator' missing from {url}"
        assert "Publisher" in content, f"Role 'Publisher' missing from {url}"

    res = admin_client.get(org_url)
    assert res.status_code == 200, f"Admin page {org_url} returned {res.status_code}"
    assert "Test Dataset" not in res.content.decode(), (
        "Dataset linked via person actor should not appear on organization page"
    )


def test_organization_actor_linked_datasets_shown_in_admin(admin_client):
    """Actor and Organization change pages show the linked dataset when there is no person."""
    org = OrganizationFactory()
    dataset = DatasetFactory(title={"en": "Test Dataset"})
    da = DatasetActorFactory(
        dataset=dataset,
        organization=org,
        person=None,
        roles=["curator"],
    )

    actor_url = reverse("admin:actors_actor_change", args=[da.pk])
    org_url = reverse("admin:actors_organization_change", args=[org.pk])

    for url in [actor_url, org_url]:
        res = admin_client.get(url)
        assert res.status_code == 200, f"Admin page {url} returned {res.status_code}"
        content = res.content.decode()
        assert "Test Dataset" in content, f"Dataset title missing from {url}"
        assert "Curator" in content, f"Role 'Curator' missing from {url}"


def test_linked_datasets_not_shown_after_dataset_deleted(admin_client):
    """Person and Organization change pages show '-' after the linked dataset is deleted.

    Deleting the dataset CASCADE-deletes the DatasetActor and its parent Actor record,
    so only the Person and Organization pages can be checked after deletion.
    """
    org = OrganizationFactory()
    person = PersonFactory()
    dataset = DatasetFactory(title={"en": "Test Dataset"})
    DatasetActorFactory(
        dataset=dataset,
        organization=org,
        person=person,
        roles=["creator"],
    )

    dataset.delete()

    person_url = reverse("admin:actors_person_change", args=[person.pk])
    org_url = reverse("admin:actors_organization_change", args=[org.pk])

    for url in [person_url, org_url]:
        res = admin_client.get(url)
        assert res.status_code == 200, f"Admin page {url} returned {res.status_code}"
        content = res.content.decode()
        assert "Test Dataset" not in content, f"Deleted dataset title still shown on {url}"
