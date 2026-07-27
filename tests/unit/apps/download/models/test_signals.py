import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core import factories
from apps.core.models.concepts import AccessType
from apps.download.models import Share
from apps.download.tasks import sync_all_revoked_shares
from apps.rems.rems_service import REMSService

pytestmark = [pytest.mark.django_db]


def test_rems_entitlement_ended(user, user2, mock_rems, requests_mock):
    """Test that closing REMS application revokes associated shares."""
    logging.disable(logging.NOTSET)
    revoke_1 = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    revoke_2 = requests_mock.post("https://download-test/api/revoke/2", status_code=200)

    catalog = factories.DataCatalogFactory(rems_enabled=True)
    dataset = factories.REMSDatasetFactory(
        data_catalog=catalog, metadata_owner__admin_organization=user.organization
    )
    service = REMSService()
    service.publish_dataset(dataset, raise_errors=True)
    application = service.create_application_for_dataset(
        user, dataset, service.get_dataset_rems_license_ids(dataset)
    )
    application2 = service.create_application_for_dataset(
        user2, dataset, service.get_dataset_rems_license_ids(dataset)
    )

    for share_user, access_id in [(user, "1"), (user2, "2")]:
        Share.objects.create(
            access_id=access_id,
            access_token=f"token-{access_id}",
            user=share_user,
            dataset=dataset,
            expires=timezone.now() + timedelta(days=7),
        )

    # Closing application should revoke associated download shares
    service.close_application_as_owner(application["application-id"])
    assert Share.objects.count() == 1
    assert list(Share.objects.values_list("access_id", flat=True)) == ["2"]
    assert len(revoke_1.request_history) == 1
    assert len(revoke_2.request_history) == 0

    service.close_application_as_owner(application2["application-id"])
    assert Share.objects.count() == 0
    assert len(revoke_1.request_history) == 1
    assert len(revoke_2.request_history) == 1


def test_revoke_fail(user, dataset_with_files, requests_mock, caplog):
    """Test that failed revocation is logged."""
    logging.disable(logging.NOTSET)
    revoke = requests_mock.post("https://download-test/api/revoke/1", status_code=500)

    Share.objects.create(
        access_id=1,
        access_token=f"token-1",
        user=user,
        dataset=dataset_with_files,
        expires=timezone.now() + timedelta(days=7),
        revoked=timezone.now(),
    )
    sync_all_revoked_shares()

    assert list(Share.objects.values_list("access_id", flat=True)) == ["1"]
    assert len(revoke.request_history) == 1

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "ERROR"
    assert "500 Server Error" in caplog.records[0].message


def test_revoke_on_access_type_change(user, requests_mock, access_type_reference_data):
    """Test that changing access type causes shares to be revoked."""
    logging.disable(logging.NOTSET)
    revoke_1 = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    revoke_2 = requests_mock.post("https://download-test/api/revoke/2", status_code=200)
    dataset = factories.PublishedDatasetFactory(
        access_rights__restriction_grounds=[],
        access_rights__access_type=AccessType.objects.get(url__endswith="/open"),
    )

    Share.objects.create(
        access_id="1",
        access_token=f"token-1",
        user=user,
        dataset=dataset,
        expires=timezone.now() + timedelta(days=7),
    )
    Share.objects.create(
        access_id="2",
        access_token=f"token-2",
        user=None,  # anonymous download session
        anonymous_download_session="sessionid",
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )

    # Change access_rights to login -> revoke anonymous download shares
    dataset.access_rights.access_type = AccessType.objects.get(url__endswith="/login")
    dataset.access_rights.save()
    dataset.signal_update()

    assert Share.objects.count() == 1
    assert len(revoke_1.request_history) == 0
    assert len(revoke_2.request_history) == 1

    # Change access type to restricted -> revoke all download shares
    dataset.access_rights.access_type = AccessType.objects.get(url__endswith="/restricted")
    dataset.access_rights.save()
    dataset.signal_update()

    assert Share.objects.count() == 0
    assert len(revoke_1.request_history) == 1
    assert len(revoke_2.request_history) == 1


def test_revoke_on_embargo_date_change(user, requests_mock, access_type_reference_data):
    """Test that changing access type causes shares to be revoked."""
    logging.disable(logging.NOTSET)
    revoke_1 = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    revoke_2 = requests_mock.post("https://download-test/api/revoke/2", status_code=200)

    # Embargo dataset that became available a week ago
    dataset = factories.PublishedDatasetFactory(
        access_rights__access_type=AccessType.objects.get(url__endswith="/embargo"),
        access_rights__available=(timezone.now() - timedelta(days=7)).date(),
    )

    Share.objects.create(
        access_id="1",
        access_token=f"token-1",
        user=user,
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )
    Share.objects.create(
        access_id="2",
        access_token=f"token-2",
        user=None,  # anonymous download session
        anonymous_download_session="sessionid",
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )

    # Change availability date to today, data still available
    dataset.access_rights.available = timezone.now().date()
    dataset.access_rights.save()
    dataset.signal_update()

    assert Share.objects.count() == 2

    # Change availability date to tomorrow -> shares should be removed
    dataset.access_rights.available = (timezone.now() + timedelta(days=1)).date()
    dataset.access_rights.save()
    dataset.signal_update()

    assert Share.objects.count() == 0
    assert len(revoke_1.request_history) == 1
    assert len(revoke_2.request_history) == 1


def test_revoke_on_dataset_deprecate(user, requests_mock):
    """Test that changing access type causes shares to be revoked."""
    logging.disable(logging.NOTSET)
    revoke = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    dataset = factories.PublishedDatasetFactory()

    Share.objects.create(
        access_id="1",
        access_token=f"token-1",
        user=user,
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )
    dataset.deprecated = timezone.now()
    dataset.save()
    dataset.signal_update()

    assert Share.objects.count() == 0
    assert len(revoke.request_history) == 1


@pytest.mark.parametrize("soft", [False, True])
def test_revoke_on_dataset_delete(user, requests_mock, soft):
    """Test that changing access type causes shares to be revoked."""
    logging.disable(logging.NOTSET)
    revoke = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    dataset = factories.PublishedDatasetFactory()

    Share.objects.create(
        access_id="1",
        access_token=f"token-1",
        user=user,
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )
    dataset.delete(soft=soft)
    assert Share.objects.count() == 0
    assert len(revoke.request_history) == 1


def test_revoke_on_user_deactivate(user, requests_mock):
    """Test that deactivating user causes shares to be revoked."""
    logging.disable(logging.NOTSET)
    revoke = requests_mock.post("https://download-test/api/revoke/1", status_code=200)
    dataset = factories.PublishedDatasetFactory()

    Share.objects.create(
        access_id="1",
        access_token=f"token-1",
        user=user,
        dataset=dataset,
        expires=(timezone.now() + timedelta(days=7)).date(),
    )

    user.is_active = False
    user.save()

    assert Share.objects.count() == 0
    assert len(revoke.request_history) == 1
