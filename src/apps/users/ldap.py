from django.conf import settings
from django.utils.module_loading import import_string
from ldap3 import (
    ALL,
    AUTO_BIND_NO_TLS,
    MOCK_SYNC,
    SAFE_SYNC,
    SIMPLE,
    Connection,
    Server,
)


class LdapIdm:
    def __init__(self):
        self.server = Server(
            settings.LDAP_HOST, port=settings.LDAP_PORT, use_ssl=True, get_info=ALL
        )
        self.conn = Connection(
            self.server,
            client_strategy=SAFE_SYNC,
            auto_bind=AUTO_BIND_NO_TLS,
            user=settings.LDAP_BIND_DN,
            password=settings.LDAP_PASSWORD,
            authentication=SIMPLE,
        )
        self.conn.bind()

    def single_value(self, response: dict | None, attribute: str) -> str | None:
        """Return first value for attribute or None if not available."""
        if not response:
            return
        try:
            return response["attributes"][attribute][0]
        except (KeyError, IndexError):
            return None

    def get_project_by_id(self, project_id) -> dict | None:
        status, result, response, _ = self.conn.search(
            "ou=Projects,ou=idm,dc=csc,dc=fi",
            f"(CSCprjNum={project_id})",
            attributes=["CSCprjNum", "CSCPrjHomeOrganization", "CSCPrjPriResp"],
        )
        return response[0] if status is True and len(result) > 0 else None

    def get_user_service_profile(self, user_dn, project_num) -> dict | None:
        user_set_dn = ",".join(user_dn.split(",")[1:])  # drop the user part
        user_name = user_dn.split(",")[0][3:]
        status, result, response, _ = self.conn.search(
            f"cn=SP_IDA01_{project_num}_{user_name},{user_set_dn}",
            "(objectclass=*)",
            attributes=["CSCServiceIDAQuotaGranter"],
        )
        return response[0] if status is True and len(result) > 0 else None

    def get_org_by_id(self, org_cn: str) -> dict | None:
        status, result, response, _ = self.conn.search(
            "ou=Organizations,ou=idm,dc=csc,dc=fi",
            f"({org_cn})",
            attributes=["schacHomeOrganization"],
        )
        return response[0] if status is True and len(result) > 0 else None

    def get_project_quota_granter(self, project_id: str) -> str | None:
        project = self.get_project_by_id(project_id)
        user_dn = self.single_value(project, "CSCPrjPriResp")
        if not user_dn:
            return

        user = self.get_user_service_profile(user_dn, project_id)
        quota_granter = self.single_value(user, "CSCServiceIDAQuotaGranter")
        if not quota_granter:
            return

        quota_granter_org_id = quota_granter.split(",")[0]
        org = self.get_org_by_id(quota_granter_org_id)
        return self.single_value(org, "schacHomeOrganization")


class MockLdapIdm(LdapIdm):
    def __init__(self):
        self.server = Server("mock_server")
        self.conn = Connection(
            self.server,
            user="cn=fake_user",
            password="password",
            client_strategy=MOCK_SYNC,
        )
        # Make MOCK_SYNC return tuples on search like SAFE_SYNC
        self.conn.strategy.thread_safe = True
        self.conn.bind()


def _get_ldap_service() -> LdapIdm:
    """Patch this function in tests to provide a custom mock LDAP service."""
    return import_string(settings.LDAP_SERVICE_CLASS)()


def get_ldap_service() -> LdapIdm:
    return _get_ldap_service()


all = ["LdapIdm", "MockLdapIdm", "get_ldap_service"]
