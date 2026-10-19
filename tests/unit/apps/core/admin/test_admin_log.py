import pytest
from django.contrib.admin import AdminSite
from django.contrib.admin.models import LogEntry
from django.forms.models import inlineformset_factory, modelform_factory
from django.test import RequestFactory
from rest_framework.reverse import reverse

from apps.common.admin import CommonAdmin, construct_changed_values_message
from apps.core import factories
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.models.catalog_record.related import Temporal
from apps.refdata.models import FieldOfScience


@pytest.mark.django_db
def test_admin_log_change(admin_user, admin_client):
    """Test creation and rendering of LogEntry values."""

    # Use simplified Dataset admin so we only have title field to handle
    class MockDatasetAdmin(CommonAdmin):
        fields = ["title"]

        # Mock message logic so middleware is not needed
        def message_user(self, request, message, *args, **kwargs):
            assert "was changed successfully" in message

    adm = MockDatasetAdmin(model=Dataset, admin_site=AdminSite())
    dataset = factories.DatasetFactory(title={"en": "OLD TITLE"})
    factory = RequestFactory()

    # Post title update to the mock admin
    url = reverse("admin:core_dataset_change", args=[dataset.pk])
    request = factory.post(url, data={"title": '{"en": "Hello there. New title"}'})
    request.user = admin_user
    request._dont_enforce_csrf_checks = True
    resp = adm.change_view(request, str(dataset.id))
    assert resp.status_code == 302
    assert LogEntry.objects.count() == 1

    # Check that the new entry is shown in the LogEntry list
    url = reverse("admin:admin_logentry_changelist")
    resp = admin_client.get(url)
    assert "core.Dataset" in resp.text
    assert "Changed Title" in resp.text

    # Check that the detail view contains old and new values for the title
    url = reverse("admin:admin_logentry_change", args=[LogEntry.objects.first().id])
    resp = admin_client.get(url)
    assert "core.Dataset" in resp.text
    assert "OLD TITLE" in resp.text
    assert "New title" in resp.text


@pytest.mark.django_db
def test_admin_log_change_message(field_of_science_reference_data):
    """Test changed_values message generation logic."""

    temporal1 = Temporal.objects.create(
        start_date="2026-11-05",
        end_date="2026-11-05",
    )
    temporal2 = Temporal.objects.create(
        start_date="2026-11-05",
        end_date="2026-11-05",
    )
    dataset = factories.DatasetFactory(
        title={"en": "Boring title"}, temporal=[temporal1, temporal2]
    )

    DatasetForm = modelform_factory(
        Dataset,
        fields=["title", "field_of_science"],
    )
    TemporalFormSet = inlineformset_factory(
        Dataset,
        Temporal,
        fields=["start_date", "end_date"],
        extra=0,
        fk_name="dataset",
        can_delete=True,
    )

    field_of_science = FieldOfScience.objects.get(
        url="http://www.yso.fi/onto/okm-tieteenala/ta113"
    )

    form = DatasetForm(
        instance=dataset,
        data={
            "title": '{"en": "Cool title"}',
            "field_of_science": [field_of_science.id],
        },
    )
    assert form.is_valid()

    formset = TemporalFormSet(
        data={
            "temporal-TOTAL_FORMS": "3",
            "temporal-INITIAL_FORMS": "2",
            "temporal-MIN_NUM_FORMS": "0",
            "temporal-MAX_NUM_FORMS": "1000",
            # changed object
            "temporal-0-id": str(temporal1.pk),
            "temporal-0-start_date": "2026-11-05",
            "temporal-0-end_date": "",
            # deleted object
            "temporal-1-id": str(temporal2.pk),
            "temporal-1-start_date": "2026-11-05",
            "temporal-1-end_date": "2027-11-05",
            "temporal-1-DELETE": "on",
            # new object
            "temporal-2-start_date": "2026-11-05",
            "temporal-2-end_date": "",
        },
        instance=dataset,
        prefix="temporal",
    )
    assert formset.is_valid()
    formset.save()

    temporal3 = Temporal.objects.order_by("-created").first()

    message = construct_changed_values_message(form, [formset])
    assert message == {
        "changed_values": [
            {
                "field": "title",
                "old": {"en": "Boring title"},
                "new": {"en": "Cool title"},
            },
            {
                "field": "field_of_science",
                "old": [],
                "new": [
                    "<FieldOfScience: Computer and information sciences>, "
                    + f"pk={field_of_science.id}",
                ],
            },
            {
                "field": "temporal",
                "added": [
                    {
                        "start_date": "2026-11-05",
                        "end_date": None,
                        "id": str(temporal3.id),
                        "dataset": f"{dataset!r}, pk={dataset.id}",
                    }
                ],
                "changed": [
                    {
                        "id": str(temporal1.id),
                        "changed_values": [
                            {"field": "end_date", "old": "2026-11-05", "new": None}
                        ],
                    }
                ],
                "deleted": [
                    {
                        "start_date": "2026-11-05",
                        "end_date": "2026-11-05",
                        "dataset": str(dataset.id),
                        "id": str(temporal2.id),
                    }
                ],
            },
        ]
    }
