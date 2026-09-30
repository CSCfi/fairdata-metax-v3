from __future__ import annotations

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.ror.models import (
    Geonames,
    GeonamesDetails,
    RorAdmin,
    RorAdminDate,
    RorOrganization,
    RorOrganizationName,
)

pytestmark = [pytest.mark.django_db]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_admin(date="2020-01-01") -> RorAdmin:
    created = RorAdminDate.objects.create(date=date, schema_version="1.0")
    modified = RorAdminDate.objects.create(date=date, schema_version="2.1")
    return RorAdmin.objects.create(created=created, last_modified=modified)


def _make_org(ror_id: str, **kwargs) -> RorOrganization:
    defaults = dict(
        status=RorOrganization.STATUS_ACTIVE,
        types=["education"],
        domains=[],
    )
    defaults.update(kwargs)
    defaults.setdefault("admin", _make_admin())
    return RorOrganization.all_objects.create(id=ror_id, **defaults)


def _make_name(org: RorOrganization, value: str, **kwargs) -> RorOrganizationName:
    defaults = dict(types=[RorOrganizationName.NAME_TYPE_LABEL], lang="en")
    defaults.update(kwargs)
    return RorOrganizationName.objects.create(organization=org, value=value, **defaults)


def _make_location(org: RorOrganization, country_code: str = "FI", **kwargs) -> Geonames:
    details = GeonamesDetails.objects.create(country_code=country_code, **kwargs)
    return Geonames.objects.create(organization=org, geonames_id=658225, geonames_details=details)


# ---------------------------------------------------------------------------
# Detail endpoint
# ---------------------------------------------------------------------------


def test_detail_returns_record_by_short_ror_id():
    """GET /v3/ror/<short-id>/ normalises and returns the organization."""
    org = _make_org("https://ror.org/01aaaaa01")
    _make_name(org, "Test University")

    response = Client().get(reverse("ror-detail", args=["01aaaaa01"]))

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "https://ror.org/01aaaaa01"
    assert data["status"] == RorOrganization.STATUS_ACTIVE
    assert any(n["value"] == "Test University" for n in data["names"])


def test_detail_returns_record_by_full_ror_url():
    """GET /v3/ror/https://ror.org/<id>/ also resolves correctly."""
    org = _make_org("https://ror.org/01aaaaa02")
    _make_name(org, "URL Org")

    short_response = Client().get(reverse("ror-detail", args=["01aaaaa02"]))
    full_response = Client().get(reverse("ror-detail", args=["https://ror.org/01aaaaa02"]))

    assert short_response.status_code == 200
    assert full_response.status_code == 200
    assert short_response.json()["id"] == full_response.json()["id"]


def test_detail_returns_404_for_unknown_id():
    """GET /v3/ror/doesnotexist/ returns 404."""
    response = Client().get(reverse("ror-detail", args=["doesnotexist"]))
    assert response.status_code == 404
    assert "detail" in response.json()


def test_detail_returns_inactive_organization():
    """Inactive records are still returned for direct ID lookup."""
    _make_org("https://ror.org/01inact01", status=RorOrganization.STATUS_INACTIVE)

    response = Client().get(reverse("ror-detail", args=["01inact01"]))

    assert response.status_code == 200
    assert response.json()["status"] == RorOrganization.STATUS_INACTIVE


def test_detail_fields_param_limits_response_fields():
    """?fields=id,status returns only those fields."""
    org = _make_org("https://ror.org/01field01")
    _make_name(org, "Field Org")

    response = Client().get(reverse("ror-detail", args=["01field01"]), {"fields": "id,status"})

    assert response.status_code == 200
    data = response.json()
    assert set(data.keys()) == {"id", "status"}
    assert data["id"] == "https://ror.org/01field01"


def test_detail_includes_nested_relations():
    """Detail response nests admin/external_ids/links/locations/relationships."""
    org = _make_org("https://ror.org/01nested1")
    _make_location(org, country_code="FI", name="Helsinki")

    response = Client().get(reverse("ror-detail", args=["01nested1"]))

    assert response.status_code == 200
    data = response.json()
    assert data["admin"]["created"]["schema_version"] == "1.0"
    assert data["locations"][0]["geonames_details"]["country_code"] == "FI"


# ---------------------------------------------------------------------------
# List endpoint — basics
# ---------------------------------------------------------------------------


def test_list_returns_200_with_count_and_results():
    """GET /v3/ror/ returns 200 with count and results keys."""
    response = Client().get(reverse("ror-list"))
    assert response.status_code == 200
    data = response.json()
    assert "count" in data
    assert "results" in data
    assert isinstance(data["results"], list)


def test_list_returns_empty_when_no_data():
    """Empty database returns count=0 and empty results."""
    response = Client().get(reverse("ror-list"))
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 0
    assert data["results"] == []


def test_list_defaults_to_active_only():
    """Without a status filter, only active organizations are returned."""
    active = _make_org("https://ror.org/01active01", status=RorOrganization.STATUS_ACTIVE)
    _make_org("https://ror.org/02inactive01", status=RorOrganization.STATUS_INACTIVE)

    response = Client().get(reverse("ror-list"))

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == active.id


# ---------------------------------------------------------------------------
# Name search
# ---------------------------------------------------------------------------


def test_list_filters_by_name():
    """?name=helsinki returns organizations matching the name."""
    org = _make_org("https://ror.org/01helsinki")
    _make_name(org, "Helsinki University")
    other = _make_org("https://ror.org/01other01")
    _make_name(other, "Other Org")

    response = Client().get(reverse("ror-list"), {"name": "helsinki"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == org.id


def test_list_name_search_without_type_searches_all_name_types():
    """Name search without name_type matches names of any type."""
    org = _make_org("https://ror.org/01acro001")
    _make_name(org, "AO", types=[RorOrganizationName.NAME_TYPE_ACRONYM])

    response = Client().get(reverse("ror-list"), {"name": "AO"})

    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_list_filters_by_name_and_specific_name_type():
    """?name=X&name_type=label only matches names carrying the label type."""
    org1 = _make_org("https://ror.org/01label01")
    _make_name(org1, "Label Match", types=[RorOrganizationName.NAME_TYPE_LABEL])
    org2 = _make_org("https://ror.org/01alias01")
    _make_name(org2, "Label Match", types=[RorOrganizationName.NAME_TYPE_ALIAS])

    response = Client().get(
        reverse("ror-list"),
        {"name": "Label Match", "name_type": RorOrganizationName.NAME_TYPE_LABEL},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == org1.id


def test_list_filters_by_name_and_multiple_name_types():
    """?name_type=label,acronym matches either type."""
    org = _make_org("https://ror.org/01multi01")
    _make_name(org, "MTU", types=[RorOrganizationName.NAME_TYPE_ACRONYM])

    response = Client().get(
        reverse("ror-list"),
        {
            "name": "MTU",
            "name_type": f"{RorOrganizationName.NAME_TYPE_LABEL},{RorOrganizationName.NAME_TYPE_ACRONYM}",
        },
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_list_name_type_invalid_returns_400():
    """?name_type=invalid returns 400."""
    response = Client().get(reverse("ror-list"), {"name_type": "invalid"})
    assert response.status_code == 400


def test_list_name_filter_does_not_duplicate_org_with_multiple_matching_names():
    """An org with two names matching the search still appears once (distinct)."""
    org = _make_org("https://ror.org/01dup0001")
    _make_name(org, "Helsinki University")
    _make_name(org, "Helsinki Univ", types=[RorOrganizationName.NAME_TYPE_ACRONYM])

    response = Client().get(reverse("ror-list"), {"name": "helsinki"})

    assert response.status_code == 200
    assert response.json()["count"] == 1


# ---------------------------------------------------------------------------
# Status filter
# ---------------------------------------------------------------------------


def test_list_status_inactive_returns_only_inactive():
    """?status=inactive returns only inactive organizations."""
    _make_org("https://ror.org/01active11", status=RorOrganization.STATUS_ACTIVE)
    inactive = _make_org("https://ror.org/02inactive11", status=RorOrganization.STATUS_INACTIVE)

    response = Client().get(reverse("ror-list"), {"status": "inactive"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == inactive.id


def test_list_status_active_and_inactive_returns_both():
    """?status=active,inactive returns orgs with either status."""
    active = _make_org("https://ror.org/01active12")
    inactive = _make_org("https://ror.org/02inactive12", status=RorOrganization.STATUS_INACTIVE)
    _make_org("https://ror.org/03withdrawn01", status=RorOrganization.STATUS_WITHDRAWN)

    response = Client().get(reverse("ror-list"), {"status": "active,inactive"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    ids = {item["id"] for item in data["results"]}
    assert ids == {active.id, inactive.id}


def test_list_status_invalid_returns_400():
    """?status=badvalue returns 400 with error detail."""
    response = Client().get(reverse("ror-list"), {"status": "badvalue"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Organization types filter
# ---------------------------------------------------------------------------


def test_list_filters_by_types():
    """?types=funder returns only organizations with that type."""
    funder = _make_org("https://ror.org/01funder1", types=["funder"])
    _make_org("https://ror.org/01educat1", types=["education"])

    response = Client().get(reverse("ror-list"), {"types": "funder"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == funder.id


def test_list_filters_by_multiple_types_matches_any():
    """?types=funder,education matches orgs with either type (array overlap)."""
    org = _make_org("https://ror.org/01multityp", types=["education", "company"])

    response = Client().get(reverse("ror-list"), {"types": "funder,education"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == org.id


def test_list_types_invalid_returns_400():
    """?types=notatype returns 400."""
    response = Client().get(reverse("ror-list"), {"types": "notatype"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Country code filter
# ---------------------------------------------------------------------------


def test_list_country_code_returns_matching_orgs():
    """?country_code=FI returns only organizations located in Finland."""
    fi = _make_org("https://ror.org/01fi0001")
    _make_location(fi, country_code="FI")
    se = _make_org("https://ror.org/01se0001")
    _make_location(se, country_code="SE")

    response = Client().get(reverse("ror-list"), {"country_code": "FI"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["id"] == fi.id


def test_list_country_code_is_case_insensitive():
    """?country_code=fi (lowercase) still matches FI records."""
    fi = _make_org("https://ror.org/01fi0002")
    _make_location(fi, country_code="FI")

    response = Client().get(reverse("ror-list"), {"country_code": "fi"})

    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_list_country_code_does_not_duplicate_org_with_multiple_locations():
    """An org with two Finnish locations still appears once (distinct)."""
    org = _make_org("https://ror.org/01twoloc1")
    _make_location(org, country_code="FI", name="Helsinki")
    _make_location(org, country_code="FI", name="Turku")

    response = Client().get(reverse("ror-list"), {"country_code": "FI"})

    assert response.status_code == 200
    assert response.json()["count"] == 1


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def test_list_pagination_defaults_to_page_size_10():
    """Default pagination returns at most 10 results per page."""
    for i in range(12):
        _make_org(f"https://ror.org/0{i:02d}pg0001")

    response = Client().get(reverse("ror-list"))

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 12
    assert len(data["results"]) == 10


def test_list_pagination_page_2_with_explicit_page_size():
    """?page=2&page_size=5 returns the second page."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}pg0002")

    response = Client().get(reverse("ror-list"), {"page": 2, "page_size": 5})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 15
    assert len(data["results"]) == 5


def test_list_pagination_page_size_capped_at_50():
    """?page_size=999 is clamped to 50 results."""
    for i in range(60):
        _make_org(f"https://ror.org/0{i:02d}pg0003")

    response = Client().get(reverse("ror-list"), {"page_size": 999})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 60
    assert len(data["results"]) == 50


def test_list_page_below_1_clamps_to_1():
    """?page=0 is treated as page 1."""
    for i in range(3):
        _make_org(f"https://ror.org/0{i:02d}pg0004")

    response = Client().get(reverse("ror-list"), {"page": 0})
    assert response.status_code == 200
    assert response.json()["count"] == 3


def test_list_page_size_below_1_clamps_to_default():
    """?page_size=0 is treated as the default page size (10)."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}sz0001")

    response = Client().get(reverse("ror-list"), {"page_size": 0})

    assert response.status_code == 200
    assert len(response.json()["results"]) == 10


def test_list_invalid_page_string_defaults_to_page_1():
    """A non-integer ?page value falls back to page 1."""
    for i in range(3):
        _make_org(f"https://ror.org/0{i:02d}pg0010")

    response = Client().get(reverse("ror-list"), {"page": "notanumber"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 3
    assert len(data["results"]) == 3


def test_list_invalid_page_size_string_defaults_to_10():
    """A non-integer ?page_size value falls back to the default page size."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}sz0010")

    response = Client().get(reverse("ror-list"), {"page_size": "bad"})

    assert response.status_code == 200
    assert len(response.json()["results"]) == 10


# ---------------------------------------------------------------------------
# Fields param on list
# ---------------------------------------------------------------------------


def test_list_fields_param_limits_each_result_item():
    """?fields=id,status returns only those fields per item."""
    org = _make_org("https://ror.org/01fields01")
    _make_name(org, "Fields Org")

    response = Client().get(reverse("ror-list"), {"fields": "id,status"})

    assert response.status_code == 200
    data = response.json()
    assert data["results"]
    assert set(data["results"][0].keys()) == {"id", "status"}


def test_list_fields_param_empty_commas_returns_full_objects():
    """?fields=, (only commas) returns full objects because fields resolves to empty."""
    org = _make_org("https://ror.org/01fc0001")
    _make_name(org, "Full Fields Org")

    response = Client().get(reverse("ror-list"), {"fields": ","})

    assert response.status_code == 200
    item = response.json()["results"][0]
    assert "id" in item
    assert "status" in item


# ---------------------------------------------------------------------------
# Unknown query params (strict mode)
# ---------------------------------------------------------------------------


def test_list_rejects_unknown_query_param():
    """An unrecognised query param is rejected in strict mode."""
    response = Client().get(reverse("ror-list"), {"bogus_param": "x"})
    assert response.status_code == 400


def test_list_no_longer_accepts_old_filter_prefixed_params():
    """The old filter_status / filter_country_code param names are no longer valid."""
    response = Client().get(reverse("ror-list"), {"filter_status": "active"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# actors /v3/organizations/ unaffected
# ---------------------------------------------------------------------------


def test_actors_organizations_endpoint_still_works():
    """GET /v3/organizations still works, unaffected by the ror app."""
    response = Client().get(reverse("organization-list"))
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Performance / N+1 guard
# ---------------------------------------------------------------------------


def test_list_query_count_bounded_regardless_of_result_count():
    """Listing fully-populated organizations executes a bounded number of queries."""
    for i in range(5):
        org = _make_org(f"https://ror.org/09perf{i:03d}")
        _make_name(org, f"Perf {i}")
        _make_location(org, country_code="FI")

    with CaptureQueriesContext(connection) as ctx:
        response = Client().get(reverse("ror-list"), {"page_size": 20})

    assert response.status_code == 200
    assert response.json()["count"] == 5
    assert len(ctx) <= 12
