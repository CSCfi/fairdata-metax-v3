import pytest
from django.conf import settings
from django.utils import timezone

from apps.core import factories
from apps.core.models.access_rights import AccessTypeChoices
from apps.core.models.catalog_record.dataset import Dataset, REMSStatus
from apps.core.models.concepts import DatasetLicense
from apps.refdata.models import License
from apps.rems.models import REMSCatalogueItem, REMSLicense
from apps.rems.rems_service import REMSService

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def rems_dataset_json(dataset_a_json, admin_organizations):
    access_rights = dataset_a_json["access_rights"]
    dataset_a_json["metadata_owner"] = {
        "user": "admin",
        "organization": "admin",
        "admin_organization": "test_org",
    }
    access_rights["access_type"] = {
        "url": "http://uri.suomi.fi/codelist/fairdata/access_type/code/permit"
    }
    access_rights["restriction_grounds"] = [
        {"url": "http://uri.suomi.fi/codelist/fairdata/restriction_grounds/code/research"}
    ]
    access_rights["rems_approval_type"] = "automatic"
    return dataset_a_json


def test_dataset_rems_approval_type(
    admin_client, rems_dataset_json, data_catalog, reference_data, settings
):
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 400

    settings.REMS_ENABLED = True
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    assert res.data["access_rights"]["rems_approval_type"] == "automatic"


def test_publish_rems_dataset(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data
):
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    dataset = Dataset.objects.get(id=res.data["id"])
    assert dataset.rems_publish_error is None
    assert dataset.rems_status == REMSStatus.PUBLISHED

    catalogue_items = REMSCatalogueItem.objects.filter(key=f"dataset-{res.data['id']}")
    assert catalogue_items.count() == 1
    item = catalogue_items.first()
    assert dataset.rems_id == item.rems_id


def test_publish_rems_dataset_missing_languages(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data
):
    rems_dataset_json["title"] = {"und": "Dataset in undefined language"}
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    dataset = Dataset.objects.get(id=res.data["id"])
    assert dataset.rems_publish_error is None
    assert dataset.rems_status == REMSStatus.PUBLISHED

    item = mock_rems.entities["catalogue-item"][1]
    assert item["localizations"]["en"]["title"] == "Dataset in undefined language"


def test_rems_dataset_missing_approval_type(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data
):
    # Catalog with rems_enabled requires "permit" datasets to have rems_approval_type
    del rems_dataset_json["access_rights"]["rems_approval_type"]
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 400
    assert "Approval type is required" in res.json()["access_rights"]["rems_approval_type"]

    # Catalog without rems_enabled does not require rems_approval_type
    data_catalog.rems_enabled = False
    data_catalog.save()
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201


def test_publish_rems_dataset_no_admin_organization(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data
):
    rems_dataset_json["metadata_owner"]["admin_organization"] = None
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    dataset = Dataset.objects.get(id=res.data["id"])
    assert dataset.rems_publish_error is None
    assert dataset.rems_status == REMSStatus.NOT_REMS  # No admin_organization, not REMS dataset

    # Adding admin_organization should make dataset ok for REMS
    res = admin_client.patch(
        f"/v3/datasets/{res.data['id']}",
        {
            "metadata_owner": {
                "user": "admin",
                "organization": "admin",
                "admin_organization": "test_org",
            }
        },
        content_type="application/json",
    )

    dataset.refresh_from_db()
    assert dataset.rems_publish_error is None
    assert dataset.rems_status == REMSStatus.PUBLISHED
    catalogue_items = REMSCatalogueItem.objects.filter(key=f"dataset-{res.data['id']}")
    assert catalogue_items.count() == 1
    item = catalogue_items.first()
    assert dataset.rems_id == item.rems_id


def test_rems_dataset_data_access_fields(
    mock_rems, admin_client, user_client, rems_dataset_json, data_catalog, reference_data
):
    access_rights = rems_dataset_json["access_rights"]
    access_rights["data_access_application_instructions"] = {"en": "This is how you apply"}
    access_rights["data_access_terms"] = {"en": "Terms here", "fi": "Käyttöehdot tähän"}
    access_rights["data_access_reviewer_instructions"] = {"en": "plz review"}

    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    dataset = Dataset.objects.get(id=res.data["id"])
    assert dataset.rems_publish_error is None
    assert dataset.rems_status == REMSStatus.PUBLISHED

    # Creator should see all fields
    access_rights = res.data["access_rights"]
    assert access_rights["rems_approval_type"] == "automatic"
    assert access_rights["data_access_application_instructions"] == {"en": "This is how you apply"}
    assert access_rights["data_access_terms"] == {"en": "Terms here", "fi": "Käyttöehdot tähän"}
    assert access_rights["data_access_reviewer_instructions"] == {"en": "plz review"}

    # Non-editor user should not see the reviewer instructions
    res = user_client.get(f"/v3/datasets/{dataset.id}", content_type="application/json")
    access_rights = res.data["access_rights"]
    assert "rems_approval_type" in access_rights
    assert "data_access_application_instructions" in access_rights
    assert "data_access_terms" in access_rights
    assert "data_access_reviewer_instructions" not in access_rights

    # Terms should be converted into a license in created REMS resource
    assert len(mock_rems.entities["resource"]) == 1
    terms_license = mock_rems.entities["resource"][1]["licenses"][0]
    assert terms_license["localizations"] == {
        "en": {"title": "Terms for data access", "textcontent": "Terms here"},
        "fi": {"title": "Käyttöluvan ehdot", "textcontent": "Käyttöehdot tähän"},
    }

    license_entity = REMSLicense.objects.get(key=f"dataset-{dataset.id}-access-terms")
    assert license_entity.custom_license_dataset == dataset


def test_publish_rems_dataset_error(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data, requests_mock
):
    requests_mock.post(
        f"{settings.REMS_BASE_URL}/api/catalogue-items/create",
        status_code=500,
        json="this failed",
    )
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    assert REMSCatalogueItem.objects.filter(key=f"dataset-{res.data['id']}").count() == 0
    dataset = Dataset.objects.get(id=res.data["id"])
    assert "this failed" in dataset.rems_publish_error
    assert dataset.rems_status == REMSStatus.ERROR
    assert dataset.rems_id is None


def test_rems_applications(mock_rems, user_client):
    dataset = factories.REMSDatasetFactory()
    service = REMSService()
    service.publish_dataset(dataset)

    # User without permission shouldn't be allowed to download data
    res = user_client.get(
        f"/v3/datasets/{dataset.id}?include_allowed_actions=true", content_type="application/json"
    )
    assert res.data["allowed_actions"]["download"] == False

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert res.json() == {"success": True, "application-id": 1}

    # Check application has been created for current user
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-applications/1", content_type="application/json"
    )
    assert res.status_code == 200
    assert res.data["application/applicant"]["userid"] == user_client._user.fairdata_username
    assert res.data["application/resources"][0]["resource/ext-id"] == f"metax-test:{dataset.id}"

    # Auto-approve is enabled, there should be an entitlement
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-entitlements", content_type="application/json"
    )
    assert res.status_code == 200
    assert len(res.data) == 1
    assert res.data[0]["resource"] == f"metax-test:{dataset.id}"
    assert res.data[0]["user"]["userid"] == user_client._user.fairdata_username

    # Data should be available now that an entitlement exists
    res = user_client.get(
        f"/v3/datasets/{dataset.id}?include_allowed_actions=true", content_type="application/json"
    )
    assert res.data["allowed_actions"]["download"] == True


def test_rems_application_manual_approval(mock_rems, user_client):
    dataset = factories.REMSDatasetFactory(access_rights__rems_approval_type="manual")
    service = REMSService()
    service.publish_dataset(dataset)

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {
            "accept_licenses": service.get_dataset_rems_license_ids(dataset),
            "field_values": [{"form": 1, "field": "project_description", "value": "hello world"}],
        },
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert res.json() == {"success": True, "application-id": 1}


def test_rems_application_manual_approval_missing_field(mock_rems, user_client):
    dataset = factories.REMSDatasetFactory(access_rights__rems_approval_type="manual")
    service = REMSService()
    service.publish_dataset(dataset)

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {
            "accept_licenses": service.get_dataset_rems_license_ids(dataset),
            # missing required field project_description
            "field_values": [{"form": 1, "field": "access_control", "value": "hello world"}],
        },
        content_type="application/json",
    )
    assert res.status_code == 400, res.data
    assert res.json() == ["Missing value for required field project_description for form 1"]
    assert mock_rems.entities["application"][1]["application/state"] == "application.state/draft"

    # Application left in draft state, resubmit it with required vlaues
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications/1/submit",
        {
            "accept_licenses": service.get_dataset_rems_license_ids(dataset),
            # missing required field project_description
            "field_values": [
                {"form": 1, "field": "access_control", "value": "hello world"},
                {"form": 1, "field": "project_description", "value": "kuvaus"},
            ],
        },
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert (
        mock_rems.entities["application"][1]["application/state"] == "application.state/submitted"
    )


def test_rems_application_manual_approval_unknown_field(mock_rems, user_client):
    dataset = factories.REMSDatasetFactory(access_rights__rems_approval_type="manual")
    service = REMSService()
    service.publish_dataset(dataset)

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {
            "accept_licenses": service.get_dataset_rems_license_ids(dataset),
            "field_values": [{"form": 1, "field": "pröject_descriptiön", "value": "hello world"}],
        },
        content_type="application/json",
    )
    assert res.status_code == 400, res.data
    assert res.json() == ["Unknown field pröject_descriptiön for form 1"]


def test_rems_application_reviewer_instructions(mock_rems, user_client, handler_client):
    dataset = factories.REMSDatasetFactory(
        access_rights__data_access_reviewer_instructions={
            "en": "Top secret instructions for reviewers"
        },
    )
    service = REMSService()
    service.publish_dataset(dataset, raise_errors=True)

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert res.json() == {"success": True, "application-id": 1}

    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-applications/1", content_type="application/json"
    )
    assert res.status_code == 200, res.data
    public_remarks = [
        e
        for e in res.json()["application/events"]
        if e["event/type"] == "application.event/remarked"
    ]
    assert len(public_remarks) == 0

    # Handler should see non-public remarks
    res = handler_client.get("/v3/rems/applications/1", content_type="application/json")
    assert res.status_code == 200, res.data
    all_remarks = [
        e
        for e in res.json()["application/events"]
        if e["event/type"] == "application.event/remarked"
    ]
    assert len(all_remarks) == 1
    assert (
        all_remarks[0]["application/comment"]
        == "Instructions for reviewers: Top secret instructions for reviewers"
    )


def test_dataset_rems_application_status(settings, mock_rems, admin_client, user_client):
    dataset = factories.REMSDatasetFactory()
    service = REMSService()

    # REMS disabled, so allowed_actions does not have REMS fields
    settings.REMS_ENABLED = False
    data = user_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"].get("rems_status") is None
    assert dataset.get_user_rems_application_status(user_client._user) == "disabled"

    # Admin does not have fairdata_username so is not a REMS user
    settings.REMS_ENABLED = True
    data = admin_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"]["rems_status"] == "not_rems_user"

    # Dataset not enabled for REMS or not published to REMS yet
    data = user_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"]["rems_status"] == "not_in_rems"

    # Dataset in REMS, user has not made an application yet
    service.publish_dataset(dataset)
    data = user_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"]["rems_status"] == "no_application"

    # Application created and submitted with auto-approve workflow
    license_ids = [l.id for l in service.get_application_base_for_dataset(dataset).licenses]
    service.create_application_for_dataset(user_client._user, dataset, accept_licenses=license_ids)
    data = user_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"]["rems_status"] == "approved"

    # Application approved but no entitlement found -> needs new application
    mock_rems.entities["entitlement"].clear()  # Remove all entitlements
    data = user_client.get(f"/v3/datasets/{dataset.id}?include_allowed_actions=true").json()
    assert data["allowed_actions"]["rems_status"] == "no_application"


def test_dataset_rems_application_base(
    settings, mock_rems, admin_client, user_client, license_reference_data
):
    ref_lic = factories.DatasetLicenseFactory(
        reference=License.objects.get(
            url="http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0"
        )
    )
    custom_lic = factories.DatasetLicenseFactory(
        title={"en": "License name", "fi": "Lisenssin nimi"}, custom_url="https://license.url"
    )
    dataset = factories.REMSDatasetFactory(
        access_rights__data_access_terms={"en": "Terms here", "fi": "Ehdot tässä"},
        access_rights__license=[ref_lic, custom_lic],
    )
    service = REMSService()
    service.publish_dataset(dataset)

    data = user_client.get(f"/v3/datasets/{dataset.id}/rems-application-base").json()
    assert data == {
        "application/licenses": [
            {
                "is_data_access_terms": True,
                "license/id": 1,
                "license/link": None,
                "license/text": {"en": "Terms here", "fi": "Ehdot tässä"},
                "license/title": {"en": "Terms for data access", "fi": "Käyttöluvan ehdot"},
                "license/type": "text",
            },
            {
                "is_data_access_terms": False,
                "license/id": 2,
                "license/link": {
                    "en": "http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0",
                    "fi": "http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0",
                },
                "license/text": None,
                "license/title": {
                    "en": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
                    "fi": "Creative Commons Nimeä 4.0 Kansainvälinen (CC BY 4.0)",
                },
                "license/type": "link",
            },
            {
                "is_data_access_terms": False,
                "license/id": 3,
                "license/link": {"en": "https://license.url", "fi": "https://license.url"},
                "license/text": None,
                "license/title": {"en": "License name", "fi": "Lisenssin nimi"},
                "license/type": "link",
            },
        ],
        "application/forms": [],
    }


def test_dataset_rems_application_base_for_manual_approval(
    settings, mock_rems, admin_client, user_client, license_reference_data
):
    ref_lic = factories.DatasetLicenseFactory(
        reference=License.objects.get(
            url="http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0"
        )
    )
    dataset = factories.REMSDatasetFactory(
        access_rights__data_access_terms={"en": "Terms here", "fi": "Ehdot tässä"},
        access_rights__rems_approval_type="manual",
        access_rights__license=[ref_lic],
    )
    service = REMSService()
    service.publish_dataset(dataset)

    data = user_client.get(f"/v3/datasets/{dataset.id}/rems-application-base").json()
    assert data == {
        "application/licenses": [
            {
                "is_data_access_terms": True,
                "license/id": 1,
                "license/link": None,
                "license/text": {"en": "Terms here", "fi": "Ehdot tässä"},
                "license/title": {"en": "Terms for data access", "fi": "Käyttöluvan ehdot"},
                "license/type": "text",
            },
            {
                "is_data_access_terms": False,
                "license/id": 2,
                "license/link": {
                    "en": "http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0",
                    "fi": "http://uri.suomi.fi/codelist/fairdata/license/code/CC-BY-4.0",
                },
                "license/text": None,
                "license/title": {
                    "en": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
                    "fi": "Creative Commons Nimeä 4.0 Kansainvälinen (CC BY 4.0)",
                },
                "license/type": "link",
            },
        ],
        "application/forms": [
            {
                "form/external-title": {
                    "en": "Data access request form",
                    "fi": "Datan lupahakemus",
                },
                "form/fields": [
                    {
                        "field/id": "project_description",
                        "field/max-length": None,
                        "field/optional": False,
                        "field/title": {
                            "en": "Description of your research project",
                            "fi": "Tutkimusprojektin kuvaus",
                        },
                        "field/type": "text",
                    },
                    {
                        "field/id": "access_control",
                        "field/max-length": None,
                        "field/optional": True,
                        "field/title": {
                            "en": "Procedures to prevent unauthorized access to the requested data",
                            "fi": "Menettelyt luvattoman pääsyn estämiseksi pyydettyihin tietoihin",
                        },
                        "field/type": "text",
                    },
                    {
                        "field/id": "other_persons",
                        "field/max-length": None,
                        "field/optional": True,
                        "field/title": {
                            "en": "Other persons presumed to get access to the requested data",
                            "fi": "Muut henkilöt joiden oletetaan saavan pääsyn pyydettyihin tietoihin",
                        },
                        "field/type": "text",
                    },
                ],
                "form/internal-name": "Data access request form",
                "form/id": 1,
                "organization": {
                    "organization/id": "csc",
                },
            },
        ],
    }


def test_list_dataset_rems_applications(mock_rems, user_client, user2_client):
    dataset = factories.REMSDatasetFactory()
    service = REMSService()
    service.publish_dataset(dataset)

    # Create applications for current user
    for idx in [1, 2, 3]:
        res = user_client.post(
            f"/v3/datasets/{dataset.id}/rems-applications",
            {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
            content_type="application/json",
        )
        assert res.status_code == 200, res.data
        assert res.json() == {"success": True, "application-id": idx}

    # Create application for user2
    res = user2_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert res.json() == {"success": True, "application-id": 4}

    # The rems-applications endpoint should only list applications for current user
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-applications", content_type="application/json"
    )
    assert res.status_code == 200
    assert len(res.data) == 3
    assert res.data[0]["application/id"] == 1
    assert res.data[1]["application/id"] == 2
    assert res.data[2]["application/id"] == 3


def test_dataset_rems_application_counts(mock_rems, user_client, admin_client):
    data_catalog = factories.DataCatalogFactory()
    data_catalog.dataset_groups_update.set([user_client._user.groups.first()])
    dataset = factories.REMSDatasetFactory(data_catalog=data_catalog)
    service = REMSService()
    service.publish_dataset(dataset)

    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data

    # REMS application counts needs editing rights to the dataset
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-application-counts", content_type="application/json"
    )
    assert res.status_code == 403

    # Add editing rights to user, try again
    dataset.permissions.editors.add(user_client._user)
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-application-counts", content_type="application/json"
    )
    assert res.status_code == 200
    assert res.data == {"approved": 1, "submitted": 0}


def test_rems_unpublish(
    mock_rems, rems_dataset_json, admin_client, user_client, reference_data, data_catalog
):
    """Test that removing dataset from REMS closes applications and archives related entities."""
    rems_dataset_json["access_rights"]["data_access_terms"] = {
        "en": "Terms here",
        "fi": "Käyttöehdot tähän",
    }
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201, res.data
    dataset = Dataset.objects.get(id=res.data["id"])
    service = REMSService()

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert res.json() == {"success": True, "application-id": 1}

    # Auto-approve is enabled, there should be an entitlement
    res = user_client.get(
        f"/v3/datasets/{dataset.id}/rems-entitlements", content_type="application/json"
    )
    assert res.status_code == 200
    assert len(res.data) == 1
    assert mock_rems.entities["entitlement"]["test_user"][1]["end"] is None

    # Open the dataset --> dataset should be removed from REMS and applications should be closed
    access_rights_json = {
        "access_rights": {
            **rems_dataset_json["access_rights"],
            "access_type": {"url": AccessTypeChoices.OPEN},
            "restriction_grounds": [],
        }
    }
    res = admin_client.patch(
        f"/v3/datasets/{dataset.id}", access_rights_json, content_type="application/json"
    )
    assert res.status_code == 200, res.data
    dataset.refresh_from_db()
    assert dataset.rems_publish_error is None

    # Catalogue item should be archived
    catalogue_item = mock_rems.entities["catalogue-item"][1]
    assert catalogue_item["archived"] == True
    assert catalogue_item["enabled"] == False

    # Resource should be archived
    resource = mock_rems.entities["resource"][1]
    assert resource["archived"] == True
    assert resource["enabled"] == False

    # Dataset-specific licenses should be archived
    custom_licenses = set(
        REMSLicense.all_objects.filter(is_custom_license=True).values_list("rems_id", flat=True)
    )
    assert len(mock_rems.entities["license"]) == 2
    custom_license_count = 0
    for lic in mock_rems.entities["license"].values():
        if lic["id"] in custom_licenses:
            # Custom license should be archived
            custom_license_count += 1
            assert lic["archived"] == True
            assert lic["enabled"] == False
        else:
            # Refdata license should not be archived
            assert lic["archived"] == False
            assert lic["enabled"] == True
    assert custom_license_count == 1

    # Application is closed and entitlement has ended
    assert mock_rems.entities["application"][1]["application/state"] == "application.state/closed"
    close_event = mock_rems.entities["application"][1]["application/events"][-1]
    assert close_event["event/type"] == "application.event/closed"
    assert "no longer in REMS" in close_event["application/comment"]

    assert mock_rems.entities["entitlement"]["test_user"][1]["end"] is not None


def test_rems_unpublish_fail(
    mock_rems, rems_dataset_json, admin_client, reference_data, data_catalog, requests_mock
):
    """Test that error when unpublishing dataset is saved to dataset.rems_publish_error."""
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201, res.data
    dataset = Dataset.objects.get(id=res.data["id"])

    requests_mock.put(
        f"{settings.REMS_BASE_URL}/api/catalogue-items/archived",
        status_code=500,
        json="this failed",
    )

    # Open the dataset --> dataset should be removed from REMS
    access_rights_json = {
        "access_rights": {
            **rems_dataset_json["access_rights"],
            "access_type": {"url": AccessTypeChoices.OPEN},
            "restriction_grounds": [],
        }
    }
    res = admin_client.patch(
        f"/v3/datasets/{dataset.id}", access_rights_json, content_type="application/json"
    )
    assert res.status_code == 200, res.data
    dataset.refresh_from_db()
    assert "this failed" in dataset.rems_publish_error


def test_dataset_rems_check(
    mock_rems, admin_client, rems_dataset_json, data_catalog, reference_data
):
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201
    _id = res.data["id"]

    res = admin_client.get(f"/v3/datasets/{_id}/rems-check", content_type="application/json")
    assert res.status_code == 200
    assert res.data == {
        "metax_rems_enabled": True,
        "data_catalog_rems_enabled": True,
        "access_type_is_permit": True,
        "dataset_is_published": True,
        "dataset_has_admin_organization": True,
        "rems_approval_type_is_set": True,
        "dataset_not_deprecated_or_removed": True,
        "dataset_in_rems": True,
    }

    # Deprecate the dataset
    Dataset.objects.get(id=_id).deprecate()
    res = admin_client.get(f"/v3/datasets/{_id}/rems-check", content_type="application/json")
    assert res.status_code == 200
    assert res.data == {
        "metax_rems_enabled": True,
        "data_catalog_rems_enabled": True,
        "access_type_is_permit": True,
        "dataset_is_published": True,
        "dataset_has_admin_organization": True,
        "rems_approval_type_is_set": True,
        "dataset_not_deprecated_or_removed": False,
        "dataset_in_rems": False,
    }

    # Create non-REMS dataset
    res = admin_client.post(
        "/v3/datasets", {"title": {"en": "hello world"}}, content_type="application/json"
    )
    assert res.status_code == 201
    _id = res.data["id"]

    res = admin_client.get(f"/v3/datasets/{_id}/rems-check", content_type="application/json")
    assert res.data == {
        "metax_rems_enabled": True,
        "data_catalog_rems_enabled": False,
        "dataset_is_published": False,
        "access_type_is_permit": False,
        "dataset_has_admin_organization": False,
        "rems_approval_type_is_set": False,
        "dataset_not_deprecated_or_removed": True,
        "dataset_in_rems": False,
    }


def test_rems_dataset_merge_draft(mock_rems, admin_client, user_client, handler_client):
    """Test that merging REMS dataset draft updates REMS localizations."""
    dataset = factories.REMSDatasetFactory(
        title={"en": "Some title"},
        metadata_owner__admin_organization="test_organization",
    )
    service = REMSService()
    service.publish_dataset(dataset, raise_errors=True)
    assert mock_rems.entities["catalogue-item"][1]["localizations"]["en"]["title"] == "Some title"

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert (
        mock_rems.entities["application"][1]["application/state"]
        == mock_rems.ApplicationState.APPROVED
    )

    # Create new draft, change title
    res = admin_client.post(
        f"/v3/datasets/{dataset.id}/create-draft",
        content_type="application/json",
    )
    assert res.status_code == 201

    draft = res.json()
    draft["title"] = {"en": "New title"}
    res = admin_client.patch(f"/v3/datasets/{draft['id']}", draft, content_type="application/json")
    assert res.status_code == 200, res.data

    res = admin_client.post(f"/v3/datasets/{draft['id']}/publish", content_type="application/json")
    assert res.status_code == 200

    # Localizations for existing catalogue item are updated, applications are unchanged
    assert len(mock_rems.entities["resource"]) == 1
    assert len(mock_rems.entities["catalogue-item"]) == 1
    assert mock_rems.entities["catalogue-item"][1]["localizations"]["en"]["title"] == "New title"
    assert (
        mock_rems.entities["application"][1]["application/state"]
        == mock_rems.ApplicationState.APPROVED
    )


def test_rems_dataset_merge_draft_change_terms(
    mock_rems, admin_client, user_client, handler_client
):
    """Test that applications are closed when changed data access terms are merged."""
    dataset = factories.REMSDatasetFactory(
        metadata_owner__admin_organization="test_organization",
        access_rights__data_access_terms={"en": "Terms for data access"},
    )
    service = REMSService()
    service.publish_dataset(dataset, raise_errors=True)

    # Create application
    res = user_client.post(
        f"/v3/datasets/{dataset.id}/rems-applications",
        {"accept_licenses": service.get_dataset_rems_license_ids(dataset)},
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    assert (
        mock_rems.entities["application"][1]["application/state"]
        == mock_rems.ApplicationState.APPROVED
    )

    # Create new draft, change terms
    res = admin_client.post(
        f"/v3/datasets/{dataset.id}/create-draft",
        content_type="application/json",
    )
    assert res.status_code == 201

    draft = res.json()
    draft["access_rights"]["data_access_terms"] = {"en": "New terms for data access"}
    res = admin_client.patch(f"/v3/datasets/{draft['id']}", draft, content_type="application/json")
    assert res.status_code == 200, res.data

    res = admin_client.post(f"/v3/datasets/{draft['id']}/publish", content_type="application/json")
    assert res.status_code == 200

    # New resource is created, old applications are closed
    assert len(mock_rems.entities["resource"]) == 2
    assert len(mock_rems.entities["catalogue-item"]) == 2
    assert (
        mock_rems.entities["application"][1]["application/state"]
        == mock_rems.ApplicationState.CLOSED
    )


def test_rems_delete_dataset(
    mock_rems, rems_dataset_json, admin_client, reference_data, data_catalog, requests_mock
):
    """Unpublish dataset from REMS on delete."""
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201, res.data
    dataset = Dataset.objects.get(id=res.data["id"])
    dataset.delete()

    # Catalogue item should be archived
    catalogue_item = mock_rems.entities["catalogue-item"][1]
    assert catalogue_item["archived"] == True
    assert catalogue_item["enabled"] == False


def test_rems_deprecate_dataset(
    mock_rems, rems_dataset_json, admin_client, reference_data, data_catalog, requests_mock
):
    """Unpublish dataset from REMS on deprecation."""
    res = admin_client.post("/v3/datasets", rems_dataset_json, content_type="application/json")
    assert res.status_code == 201, res.data

    dataset = Dataset.objects.get(id=res.data["id"])
    dataset.deprecate()

    # Catalogue item should be archived
    catalogue_item = mock_rems.entities["catalogue-item"][1]
    assert catalogue_item["archived"] == True
    assert catalogue_item["enabled"] == False
