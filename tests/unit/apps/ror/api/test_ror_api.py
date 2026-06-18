from __future__ import annotations

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.ror.models import RorOrganization, RorOrganizationName

pytestmark = [pytest.mark.django_db]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_org(ror_id: str, **kwargs) -> RorOrganization:
    defaults = dict(
        status=RorOrganization.STATUS_ACTIVE,
        primary_name="Test Org",
        types=["Education"],
        country_code="FI",
        country_subdivision_code="FI-18",
        continent_code="EU",
        external_ids={},
        locations=[],
        links=[],
        redirects=[],
        relationships=[],
        raw_record={"id": ror_id},
    )
    defaults.update(kwargs)
    return RorOrganization.all_objects.create(ror_id=ror_id, **defaults)


def _make_name(org: RorOrganization, name: str, **kwargs) -> RorOrganizationName:
    defaults = dict(
        type=RorOrganizationName.NAME_TYPE_LABEL,
        language="en",
        is_primary=True,
    )
    defaults.update(kwargs)
    return RorOrganizationName.objects.create(organization=org, name=name, **defaults)


# ---------------------------------------------------------------------------
# Detail endpoint (T-09, T-10, T-11)
# ---------------------------------------------------------------------------

def test_detail_returns_record_by_short_ror_id():
    """GET /v3/ror/<short-id>/ normalises and returns the organization."""
    org = _make_org("https://ror.org/01aaaaa01", primary_name="Test University")
    _make_name(org, "Test University")

    response = Client().get(reverse("ror-detail", args=["01aaaaa01"]))

    assert response.status_code == 200
    data = response.json()
    assert data["ror_id"] == "https://ror.org/01aaaaa01"
    assert data["primary_name"] == "Test University"
    assert data["status"] == RorOrganization.STATUS_ACTIVE
    assert data["country_code"] == "FI"
    assert any(n["name"] == "Test University" for n in data["names"])


def test_detail_returns_record_by_full_ror_url():
    """GET /v3/ror/https://ror.org/<id>/ also resolves correctly."""
    org = _make_org("https://ror.org/01aaaaa02")
    _make_name(org, "URL Org")

    short_response = Client().get(reverse("ror-detail", args=["01aaaaa02"]))
    full_response = Client().get(reverse("ror-detail", args=["https://ror.org/01aaaaa02"]))

    assert short_response.status_code == 200
    assert full_response.status_code == 200
    assert short_response.json()["ror_id"] == full_response.json()["ror_id"]


def test_detail_returns_404_for_unknown_id():
    """GET /v3/ror/doesnotexist/ returns 404."""
    response = Client().get(reverse("ror-detail", args=["doesnotexist"]))
    assert response.status_code == 404
    assert "detail" in response.json()


def test_detail_returns_raw_record():
    """Detail response includes the raw_record field (T-09)."""
    org = _make_org("https://ror.org/09rawrec01", raw_record={"id": "https://ror.org/09rawrec01", "extra": True})

    response = Client().get(reverse("ror-detail", args=["09rawrec01"]))

    assert response.status_code == 200
    assert "raw_record" in response.json()


def test_detail_returns_inactive_organization():
    """Inactive records are still returned for direct ID lookup."""
    org = _make_org("https://ror.org/01inact01", status=RorOrganization.STATUS_INACTIVE)

    response = Client().get(reverse("ror-detail", args=["01inact01"]))

    assert response.status_code == 200
    assert response.json()["status"] == RorOrganization.STATUS_INACTIVE


def test_detail_fields_param_limits_response_fields():
    """?fields=ror_id returns only that field (T-12 for detail)."""
    org = _make_org("https://ror.org/01field01", primary_name="Field Org")
    _make_name(org, "Field Org")

    response = Client().get(reverse("ror-detail", args=["01field01"]), {"fields": "ror_id"})

    assert response.status_code == 200
    data = response.json()
    assert set(data.keys()) == {"ror_id"}
    assert data["ror_id"] == "https://ror.org/01field01"


# ---------------------------------------------------------------------------
# List endpoint — basics (T-01)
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


def test_list_omits_raw_record_from_results():
    """List items do not include raw_record (T-16)."""
    org = _make_org("https://ror.org/09light01", raw_record={"id": "https://ror.org/09light01"})
    _make_name(org, "Lightweight Org")

    response = Client().get(reverse("ror-list"))

    assert response.status_code == 200
    data = response.json()
    assert data["results"]
    assert "raw_record" not in data["results"][0]


def test_list_defaults_to_active_only():
    """Without filter_status, only active organizations are returned."""
    active = _make_org("https://ror.org/01active01", status=RorOrganization.STATUS_ACTIVE)
    _make_org("https://ror.org/02inactive01", status=RorOrganization.STATUS_INACTIVE)

    response = Client().get(reverse("ror-list"))

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == active.ror_id


# ---------------------------------------------------------------------------
# Name search (T-02)
# ---------------------------------------------------------------------------

def test_list_filters_by_name():
    """?name=helsinki returns organizations matching the name."""
    org = _make_org("https://ror.org/01helsinki", primary_name="Helsinki University")
    _make_name(org, "Helsinki University")
    other = _make_org("https://ror.org/01other01", primary_name="Other Org")
    _make_name(other, "Other Org")

    response = Client().get(reverse("ror-list"), {"name": "helsinki"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == org.ror_id


def test_list_name_search_without_type_searches_all_name_types():
    """Name search without name_type matches names of any type."""
    org = _make_org("https://ror.org/01acro001", primary_name="Acronym Org")
    _make_name(org, "AO", type=RorOrganizationName.NAME_TYPE_ACRONYM, is_primary=False)

    response = Client().get(reverse("ror-list"), {"name": "AO"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1


def test_list_filters_by_name_and_specific_name_type():
    """?name=X&name_type=label only matches label-type names."""
    org1 = _make_org("https://ror.org/01label01", primary_name="Label Match")
    _make_name(org1, "Label Match", type=RorOrganizationName.NAME_TYPE_LABEL)
    org2 = _make_org("https://ror.org/01alias01", primary_name="Alias Org")
    _make_name(org2, "Label Match", type=RorOrganizationName.NAME_TYPE_ALIAS, is_primary=False)

    response = Client().get(
        reverse("ror-list"),
        {"name": "Label Match", "name_type": RorOrganizationName.NAME_TYPE_LABEL},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == org1.ror_id


def test_list_filters_by_name_and_multiple_name_types():
    """?name_type=label,acronym matches both types."""
    org = _make_org("https://ror.org/01multi01", primary_name="Multi Type Org")
    _make_name(org, "MTU", type=RorOrganizationName.NAME_TYPE_ACRONYM, is_primary=False)

    response = Client().get(
        reverse("ror-list"),
        {"name": "MTU", "name_type": f"{RorOrganizationName.NAME_TYPE_LABEL},{RorOrganizationName.NAME_TYPE_ACRONYM}"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1


def test_list_name_type_invalid_returns_400():
    """?name_type=invalid returns 400 (T-05)."""
    response = Client().get(reverse("ror-list"), {"name_type": "invalid"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Status filter (T-03, T-04)
# ---------------------------------------------------------------------------

def test_list_filter_status_inactive_returns_only_inactive():
    """?filter_status=inactive returns only inactive organizations (T-03)."""
    _make_org("https://ror.org/01active11", status=RorOrganization.STATUS_ACTIVE)
    inactive = _make_org("https://ror.org/02inactive11", status=RorOrganization.STATUS_INACTIVE, primary_name="Inactive")

    response = Client().get(reverse("ror-list"), {"filter_status": "inactive"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == inactive.ror_id


def test_list_filter_status_active_and_inactive_returns_both():
    """?filter_status=active,inactive returns orgs with either status."""
    active = _make_org("https://ror.org/01active12")
    inactive = _make_org("https://ror.org/02inactive12", status=RorOrganization.STATUS_INACTIVE, primary_name="Inactive")
    _make_org("https://ror.org/03withdrawn01", status=RorOrganization.STATUS_WITHDRAWN, primary_name="Withdrawn")

    response = Client().get(reverse("ror-list"), {"filter_status": "active,inactive"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    ids = {item["ror_id"] for item in data["results"]}
    assert ids == {active.ror_id, inactive.ror_id}


def test_list_filter_status_invalid_returns_400():
    """?filter_status=badvalue returns 400 with error detail (T-04)."""
    response = Client().get(reverse("ror-list"), {"filter_status": "badvalue"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Country filter (T-06)
# ---------------------------------------------------------------------------

def test_list_filter_country_code_returns_matching_orgs():
    """?filter_country_code=FI returns only Finnish organizations (T-06)."""
    fi = _make_org("https://ror.org/01fi0001", country_code="FI")
    _make_org("https://ror.org/01se0001", country_code="SE", primary_name="Swedish Org")

    response = Client().get(reverse("ror-list"), {"filter_country_code": "FI"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == fi.ror_id


def test_list_filter_country_code_is_case_insensitive():
    """?filter_country_code=fi (lowercase) still matches FI records."""
    fi = _make_org("https://ror.org/01fi0002", country_code="FI")

    response = Client().get(reverse("ror-list"), {"filter_country_code": "fi"})

    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_list_filter_country_code_multiple_values():
    """?filter_country_code=fi,SE returns orgs from both countries."""
    fi = _make_org("https://ror.org/02fi0002", country_code="FI")
    se = _make_org("https://ror.org/02se0002", country_code="SE", primary_name="Swedish")
    _make_org("https://ror.org/02no0002", country_code="NO", primary_name="Norwegian")

    response = Client().get(reverse("ror-list"), {"filter_country_code": "fi, SE ,"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    assert {item["ror_id"] for item in data["results"]} == {fi.ror_id, se.ror_id}


# ---------------------------------------------------------------------------
# Pagination (T-07, T-08)
# ---------------------------------------------------------------------------

def test_list_pagination_defaults_to_page_size_10():
    """Default pagination returns at most 10 results per page."""
    for i in range(12):
        _make_org(f"https://ror.org/0{i:02d}pg0001", primary_name=f"Paged {i}")

    response = Client().get(reverse("ror-list"))

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 12
    assert len(data["results"]) == 10


def test_list_pagination_page_2_with_explicit_page_size(db):
    """?page=2&page_size=5 returns the second page (T-07)."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}pg0002", primary_name=f"Paged {i}")

    response = Client().get(reverse("ror-list"), {"page": 2, "page_size": 5})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 15
    assert len(data["results"]) == 5


def test_list_pagination_page_size_capped_at_50():
    """?page_size=999 is clamped to 50 results (T-08)."""
    for i in range(60):
        _make_org(f"https://ror.org/0{i:02d}pg0003", primary_name=f"Cap {i}")

    response = Client().get(reverse("ror-list"), {"page_size": 999})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 60
    assert len(data["results"]) == 50


def test_list_page_below_1_clamps_to_1():
    """?page=0 or negative is treated as page 1."""
    for i in range(3):
        _make_org(f"https://ror.org/0{i:02d}pg0004", primary_name=f"Clamp {i}")

    response = Client().get(reverse("ror-list"), {"page": 0})
    assert response.status_code == 200
    assert response.json()["count"] == 3


# ---------------------------------------------------------------------------
# Fields param on list (T-12)
# ---------------------------------------------------------------------------

def test_list_fields_param_limits_each_result_item():
    """?fields=ror_id,primary_name returns only those fields per item."""
    org = _make_org("https://ror.org/01fields01", primary_name="Fields Org")
    _make_name(org, "Fields Org")

    response = Client().get(reverse("ror-list"), {"fields": "ror_id,primary_name"})

    assert response.status_code == 200
    data = response.json()
    assert data["results"]
    assert set(data["results"][0].keys()) == {"ror_id", "primary_name"}


# ---------------------------------------------------------------------------
# actors /v3/organizations/ unaffected (T-13)
# ---------------------------------------------------------------------------

def test_actors_organizations_endpoint_still_works():
    """GET /v3/organizations/ is still reachable and returns 200 (T-13)."""
    response = Client().get(reverse("organization-list"))
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Performance / N+1 guard
# ---------------------------------------------------------------------------

def test_list_query_count_bounded_without_filters():
    """Listing organizations executes a bounded number of queries (no N+1)."""
    for i in range(20):
        org = _make_org(f"https://ror.org/09perf{i:03d}", primary_name=f"Perf {i}")
        _make_name(org, f"Perf {i}")

    with CaptureQueriesContext(connection) as ctx:
        response = Client().get(reverse("ror-list"), {"page_size": 20})

    assert response.status_code == 200
    assert response.json()["count"] == 20
    assert len(ctx) <= 5


# ---------------------------------------------------------------------------
# Pagination edge cases
# ---------------------------------------------------------------------------

def test_list_page_size_below_1_clamps_to_default():
    """?page_size=0 is treated as the default page size (10)."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}sz0001", primary_name=f"Sz {i}")

    response = Client().get(reverse("ror-list"), {"page_size": 0})

    assert response.status_code == 200
    assert len(response.json()["results"]) == 10


def test_list_invalid_page_string_defaults_to_page_1():
    """A non-integer ?page value falls back to page 1."""
    for i in range(3):
        _make_org(f"https://ror.org/0{i:02d}pg0010", primary_name=f"Pg {i}")

    response = Client().get(reverse("ror-list"), {"page": "notanumber"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 3
    assert len(data["results"]) == 3


def test_list_invalid_page_size_string_defaults_to_10():
    """A non-integer ?page_size value falls back to the default page size."""
    for i in range(15):
        _make_org(f"https://ror.org/0{i:02d}sz0010", primary_name=f"SzStr {i}")

    response = Client().get(reverse("ror-list"), {"page_size": "bad"})

    assert response.status_code == 200
    assert len(response.json()["results"]) == 10


# ---------------------------------------------------------------------------
# filter_status — withdrawn
# ---------------------------------------------------------------------------

def test_list_filter_status_withdrawn_returns_only_withdrawn():
    """?filter_status=withdrawn returns only withdrawn organizations."""
    _make_org("https://ror.org/01wd0001", status=RorOrganization.STATUS_ACTIVE)
    withdrawn = _make_org(
        "https://ror.org/01wd0002",
        status=RorOrganization.STATUS_WITHDRAWN,
        primary_name="Withdrawn Org",
    )

    response = Client().get(reverse("ror-list"), {"filter_status": "withdrawn"})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == withdrawn.ror_id


# ---------------------------------------------------------------------------
# filter_status — empty-after-split
# ---------------------------------------------------------------------------

def test_list_filter_status_empty_commas_returns_active_only():
    """filter_status consisting only of commas/spaces defaults to active."""
    active = _make_org("https://ror.org/01es0001", status=RorOrganization.STATUS_ACTIVE)
    _make_org("https://ror.org/01es0002", status=RorOrganization.STATUS_INACTIVE, primary_name="Inactive")

    response = Client().get(reverse("ror-list"), {"filter_status": " , "})

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["results"][0]["ror_id"] == active.ror_id


# ---------------------------------------------------------------------------
# fields param — edge cases
# ---------------------------------------------------------------------------

def test_list_fields_param_empty_commas_returns_full_objects():
    """?fields=, (only commas) returns full objects because fields resolves to None."""
    org = _make_org("https://ror.org/01fc0001", primary_name="Full Fields Org")
    _make_name(org, "Full Fields Org")

    response = Client().get(reverse("ror-list"), {"fields": ","})

    assert response.status_code == 200
    item = response.json()["results"][0]
    assert "ror_id" in item
    assert "primary_name" in item
