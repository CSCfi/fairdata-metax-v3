import pytest
from rest_framework.reverse import reverse

from apps.retriever.services.datacite_conversion import DataciteToMetax

pytestmark = pytest.mark.django_db


@pytest.fixture
def datacite_url():
    return reverse("datasets-convert-from-datacite")


@pytest.fixture
def datacite_payload():
    return {
        "data": {
            "attributes": {
                "doi": "10.1234/abcd",
                "titles": [{"title": "A dataset about testing", "lang": "en"}],
                "descriptions": [
                    {
                        "description": "An abstract of the dataset.",
                        "descriptionType": "Abstract",
                        "lang": "en",
                    }
                ],
                "creators": [
                    {
                        "name": "Ada Lovelace",
                        "givenName": "Ada",
                        "familyName": "Lovelace",
                        "nameIdentifiers": [
                            {
                                "nameIdentifier": "0000-0000-0000-0000",
                                "nameIdentifierScheme": "ORCID",
                            }
                        ],
                    }
                ],
                "publisher": {"name": "Publishing House"},
                "language": "en",
                "publicationYear": 2020,
            }
        }
    }


def test_convert_from_datacite_returns_metax_json(client, datacite_url, datacite_payload, reference_data):
    response = client.post(datacite_url, datacite_payload, content_type="application/json")
    assert response.status_code == 200
    assert response.data == DataciteToMetax().convert(datacite_payload)


def test_convert_from_datacite_response_contains_converted_title(
    client, datacite_url, datacite_payload, reference_data
):
    response = client.post(datacite_url, datacite_payload, content_type="application/json")
    assert response.status_code == 200
    assert response.data["title"] == {"en": "A dataset about testing"}
    assert response.data["persistent_identifier"] == "doi:10.1234/abcd"


def test_convert_from_datacite_accepts_bare_attributes(client, datacite_url, reference_data):
    payload = {"doi": "10.1/xyz", "titles": [{"title": "Bare attrs dataset", "lang": "en"}]}
    response = client.post(datacite_url, payload, content_type="application/json")
    assert response.status_code == 200
    assert response.data["persistent_identifier"] == "doi:10.1/xyz"


def test_convert_from_datacite_rejects_get(client, datacite_url):
    response = client.get(datacite_url)
    assert response.status_code == 405
