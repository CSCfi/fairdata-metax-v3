import pytest

from apps.users.models import AdminOrganization
from tests.utils import matchers

from apps.users.serializers import AdminOrganizationModelSerializer

pytestmark = [pytest.mark.django_db]


def test_auth_user_view(user, user_client, admin_organizations):
    userdata = user_client.get("/v3/auth/user").json()
    assert userdata == {
        "is_authenticated": True,
        "first_name": "Teppo",
        "last_name": "Testaaja",
        "username": "test_user",
        "organization": "test_organization",
        "admin_organizations": ["admin.org"],
        "available_admin_organizations": AdminOrganizationModelSerializer(
            admin_organizations, many=True
        ).data,
        "csc_projects": [],
        "groups": ["fairdata_users"],
        "metax_csrf_token": matchers.Any(type=str),
        "dataset_count": 0,
        "is_pas_management_user": False,
    }


def test_auth_user_view_anonymous(client):
    userdata = client.get("/v3/auth/user").json()
    assert userdata["is_authenticated"] == False
    userdata.pop("metax_csrf_token")
    assert all(not value for value in userdata.values())
