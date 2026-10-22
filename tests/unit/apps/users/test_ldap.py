import pytest

import apps.users.ldap
from apps.users.ldap import MockLdapIdm

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def ldap_service(monkeypatch: pytest.MonkeyPatch) -> MockLdapIdm:
    service = MockLdapIdm()
    monkeypatch.setattr(apps.users.ldap, "_get_ldap_service", lambda: service)
    conn = service.conn

    # Project
    conn.strategy.add_entry(
        "cn=test_prj123,ou=Academic,ou=Projects,ou=idm,dc=csc,dc=fi",
        {
            "objectClass": ["CSCProject"],
            "CSCprjNum": ["test_prj123"],
            "CSCPrjPriResp": [
                "cn=testuser,ou=Users,ou=idm,DC=csc,DC=fi",
            ],
        },
    )

    # Service profile
    conn.strategy.add_entry(
        "cn=SP_IDA01_test_prj123_testuser,ou=Users,ou=idm,dc=csc,dc=fi",
        {
            "objectClass": ["person"],
            "CSCServiceIDAQuotaGranter": ["cn=quota_org,ou=Organizations,ou=idm,DC=csc,DC=fi"],
        },
    )

    # Organization
    conn.strategy.add_entry(
        "cn=quota_org,ou=Organizations,ou=idm,dc=csc,dc=fi",
        {
            "objectClass": ["top"],
            "quota_org": ["cn=quota_org"],
            "schacHomeOrganization": ["test_org"],
        },
    )

    return service


def test_ldap_service(ldap_service: MockLdapIdm):
    granter = ldap_service.get_project_quota_granter("test_prj123")
    assert granter == "test_org"
