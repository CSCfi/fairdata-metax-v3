from datetime import timedelta

import jwt
import pytest
from django.conf import settings as django_settings
from django.utils import timezone


@pytest.fixture
def user_as_json():
    return {"username": "test_user", "password": "teppo"}


@pytest.fixture
def sso_format_datetime():
    def f(dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    return f


@pytest.fixture
def get_sso_token():
    def f(sso_session):
        return jwt.encode(sso_session, key=django_settings.SSO_SECRET_KEY)

    return f


@pytest.fixture
def sso_session_teppo(sso_format_datetime):
    now = timezone.now()
    exp = now + timedelta(days=1)
    return {
        "authenticated_user": {
            "email": "fairdata-test@postit.csc.fi",
            "firstname": "fd_teppo_first",
            "id": "fd_teppo3",
            "identity_provider": "CSCID",
            "lastname": "fd_teppo_läst",
            "organization": {"id": "csc.fi", "name": "CSC - Tieteen tietotekniikan keskus Oy"},
        },
        "exp": exp.timestamp(),
        "expiration": sso_format_datetime(exp),
        "fairdata_user": {"id": "fd_teppo3", "locked": False},
        "id": "2023-05-29-063118c7d228be69bf40be89e9d6c221b3d23e",
        "initiated": sso_format_datetime(now),
        "initiating_service": "METAX",
        "language": "en",
        "projects": {"fd_teppo3_project": {"services": ["ETSIN", "IDA", "QVAIN"]}},
        "redirect_url": "https://qvain.fd-dev.csc.fi",
        "services": {
            "IDA": {"projects": ["fd_teppo3_project"]},
            "QVAIN": {"admin_organizations": ["csc.fi"]},
        },
    }


@pytest.fixture
def sso_session_pas_user(sso_format_datetime):
    now = timezone.now()
    exp = now + timedelta(days=1)
    return {
        "authenticated_user": {
            "email": "fairdata-test@postit.csc.fi",
            "firstname": "fd_pas_user_propose_first",
            "id": "fd_pas_user_propose",
            "identity_provider": "CSCID",
            "lastname": "fd_pas_user_propose_l\u00e4st",
            "organization": {"id": "csc.fi", "name": "CSC - Tieteen tietotekniikan keskus Oy"},
        },
        "exp": exp.timestamp(),
        "expiration": sso_format_datetime(exp),
        "fairdata_user": {"id": "fd_pas_user_propose", "locked": False},
        "id": "2026-09-08-09594195acbe7591a84794a6b0936d12120eb2",
        "initiated": sso_format_datetime(now),
        "initiating_service": "PAS",
        "language": "en",
        "redirect_url": "https://sso.fd-test.csc.fi/test",
        "services": {
            "PAS": {"agreements": {"urn:uuid:abcd1234-abcd-1234-5678-abcd1234abcd": ["propose"]}},
        },
        "user_groups": [
            "Personal group of fd_pas_user_propose",
            "FPAS-MGMT:UserOrg:Propose",
        ],
    }
