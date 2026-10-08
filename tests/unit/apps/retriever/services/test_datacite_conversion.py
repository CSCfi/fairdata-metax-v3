import pytest

from apps.core import factories
from apps.refdata.models import AccessType, License
from apps.retriever.services.datacite_conversion import (
    EMBARGO_ACCESS_TYPE_URL,
    OPEN_ACCESS_TYPE_URL,
    OTHER_LICENSE_URL,
    RESTRICTED_ACCESS_TYPE_URL,
    DataciteToMetax,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def converter():
    return DataciteToMetax()


# ---------------------------------------------------------------------------
# convert() input shape handling
# ---------------------------------------------------------------------------


def minimal_attrs(**overrides):
    attrs = {
        "doi": "10.1234/abcd",
        "titles": [{"title": "A title", "lang": "en"}],
    }
    attrs.update(overrides)
    return attrs


def test_convert_accepts_full_api_response(converter):
    result = converter.convert({"data": {"attributes": minimal_attrs()}})
    assert result["persistent_identifier"] == "doi:10.1234/abcd"
    assert result["title"] == {"en": "A title"}


def test_convert_accepts_bare_attributes_wrapper(converter):
    result = converter.convert({"attributes": minimal_attrs()})
    assert result["persistent_identifier"] == "doi:10.1234/abcd"


def test_convert_accepts_plain_attributes_dict(converter):
    result = converter.convert(minimal_attrs())
    assert result["persistent_identifier"] == "doi:10.1234/abcd"


def test_convert_includes_relation_spatial_and_projects(converter):
    result = converter.convert(
        minimal_attrs(
            relatedIdentifiers=[
                {"relatedIdentifier": "10.5/x", "relatedIdentifierType": "DOI", "relationType": "Cites"}
            ],
            geoLocations=[{"geoLocationPlace": "Helsinki"}],
            fundingReferences=[{"funderName": "Some Funder"}],
        )
    )
    assert result["relation"][0]["entity"]["entity_identifier"] == "https://doi.org/10.5/x"
    assert result["spatial"] == [{"geographic_name": "Helsinki"}]
    assert result["projects"][0]["funding"][0]["funder"]["organization"]["pref_label"] == {
        "en": "Some Funder"
    }


# ---------------------------------------------------------------------------
# persistent_identifier / doi
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "doi, expected",
    [
        ("10.1234/abcd", "doi:10.1234/abcd"),
        ("doi:10.1234/abcd", "doi:10.1234/abcd"),
        ("", None),
    ],
)
def test_convert_persistent_identifier(converter, doi, expected):
    result = converter.convert(minimal_attrs(doi=doi))
    if expected is None:
        assert "persistent_identifier" not in result
    else:
        assert result["persistent_identifier"] == expected


# ---------------------------------------------------------------------------
# title / description
# ---------------------------------------------------------------------------


def test_convert_title_skips_alternative_titles(converter):
    titles = [
        {"title": "Main title", "lang": "en"},
        {"title": "Alt title", "lang": "fi", "titleType": "AlternativeTitle"},
    ]
    assert converter._convert_title(titles) == {"en": "Main title"}


def test_convert_title_falls_back_to_first_when_all_have_titletype(converter):
    titles = [{"title": "Subtitle", "lang": "en", "titleType": "Subtitle"}]
    assert converter._convert_title(titles) == {"en": "Subtitle"}


def test_convert_title_empty_list(converter):
    assert converter._convert_title([]) == {}


def test_convert_title_uses_default_lang_when_missing(converter):
    assert converter._convert_title([{"title": "No lang"}], default_lang="fi") == {
        "fi": "No lang"
    }


def test_convert_description_prefers_abstract(converter):
    descriptions = [
        {"description": "Methods text", "descriptionType": "Methods", "lang": "en"},
        {"description": "Abstract text", "descriptionType": "Abstract", "lang": "en"},
    ]
    assert converter._convert_description(descriptions) == {"en": "Abstract text"}


def test_convert_description_falls_back_to_first_entry(converter):
    descriptions = [{"description": "Only text", "descriptionType": "Methods", "lang": "en"}]
    assert converter._convert_description(descriptions) == {"en": "Only text"}


def test_convert_description_empty_list(converter):
    assert converter._convert_description([]) == {}


def test_infer_default_language_prefers_explicit_language(converter):
    assert converter._infer_default_language({"language": "sv", "titles": [{"lang": "fi"}]}) == "sv"


def test_infer_default_language_falls_back_to_title_lang(converter):
    assert converter._infer_default_language({"titles": [{"lang": "fi"}]}) == "fi"


def test_infer_default_language_defaults_to_en(converter):
    assert converter._infer_default_language({}) == "en"


# ---------------------------------------------------------------------------
# language reference data lookup
# ---------------------------------------------------------------------------


def test_convert_language_resolves_via_iso639_1_map(converter, language_reference_data):
    result = converter._convert_language("en")
    assert result is not None
    assert result["url"] == "http://lexvo.org/id/iso639-3/eng"


def test_convert_language_resolves_via_raw_iso639_3_code(converter):
    factories.LanguageFactory(url="http://lexvo.org/id/iso639-3/fin", in_scheme="http://lexvo.org/id/")
    # "fin" itself is not a key in LANGUAGE_CODE_TO_LEXVO, so this exercises the
    # fallback lookup by raw code.
    result = converter._convert_language("fin")
    assert result is not None
    assert result["url"] == "http://lexvo.org/id/iso639-3/fin"


def test_convert_language_returns_none_when_not_found(converter):
    assert converter._convert_language("xx") is None


def test_convert_language_returns_none_for_empty_code(converter):
    assert converter._convert_language("") is None


def test_convert_languages_in_full_convert(converter, language_reference_data):
    result = converter.convert(minimal_attrs(language="fi"))
    assert len(result["language"]) == 1
    assert result["language"][0]["url"] == "http://lexvo.org/id/iso639-3/fin"


def test_convert_languages_omits_unresolved_language(converter):
    result = converter.convert(minimal_attrs(language="xx"))
    assert result["language"] == []


# ---------------------------------------------------------------------------
# access rights / license resolution
# ---------------------------------------------------------------------------


def test_convert_access_rights_uses_open_access_type(converter, access_type_reference_data):
    result = converter._convert_access_rights([])
    assert result["access_type"]["url"] == OPEN_ACCESS_TYPE_URL
    assert result["license"] == []
    assert result["restriction_grounds"] == []


def test_convert_access_rights_falls_back_when_access_type_missing(converter):
    result = converter._convert_access_rights([])
    assert result["access_type"] == {"url": OPEN_ACCESS_TYPE_URL}


def test_convert_access_rights_embargo_from_rights_uri(converter, access_type_reference_data):
    rights_list = [{"rightsUri": "info:eu-repo/semantics/embargoedAccess"}]
    result = converter._convert_access_rights(rights_list)
    assert result["access_type"]["url"] == EMBARGO_ACCESS_TYPE_URL
    assert "available" not in result


def test_convert_access_rights_embargo_from_coar_uri(converter, access_type_reference_data):
    rights_list = [{"rightsUri": "http://purl.org/coar/access_right/c_f1cf"}]
    result = converter._convert_access_rights(rights_list)
    assert result["access_type"]["url"] == EMBARGO_ACCESS_TYPE_URL


def test_convert_access_rights_embargo_with_available_date(converter, access_type_reference_data):
    dates = [{"date": "2027-01-01", "dateType": "Available"}]
    result = converter._convert_access_rights([], dates)
    assert result["access_type"]["url"] == EMBARGO_ACCESS_TYPE_URL
    assert result["available"] == "2027-01-01"


def test_convert_access_rights_restricted_from_rights_uri(converter, access_type_reference_data):
    rights_list = [{"rightsUri": "info:eu-repo/semantics/restrictedAccess"}]
    result = converter._convert_access_rights(rights_list)
    assert result["access_type"]["url"] == RESTRICTED_ACCESS_TYPE_URL


def test_resolve_license_by_rights_identifier(converter):
    factories.LicenseFactory(
        url="https://example.com/license/cc-by",
        license_identifier="CC-BY-4.0",
    )
    result = converter._resolve_license({"rightsIdentifier": "cc-by-4.0"})
    assert result["url"] == "https://example.com/license/cc-by"


def test_resolve_license_by_rights_uri(converter, license_reference_data):
    result = converter._resolve_license(
        {"rightsUri": "http://uri.suomi.fi/codelist/fairdata/license/code/CC0-1.0"}
    )
    assert result["url"] == "http://uri.suomi.fi/codelist/fairdata/license/code/CC0-1.0"


def test_resolve_license_by_same_as(converter):
    factories.LicenseFactory(
        url="https://example.com/license/custom",
        same_as=["https://spdx.org/licenses/MIT"],
    )
    result = converter._resolve_license({"rightsUri": "https://spdx.org/licenses/MIT"})
    assert result["url"] == "https://example.com/license/custom"


def test_resolve_license_falls_back_to_other(converter, license_reference_data):
    result = converter._resolve_license({"rightsUri": "https://example.com/unknown"})
    assert result["url"] == OTHER_LICENSE_URL


def test_resolve_license_falls_back_to_bare_url_when_other_license_missing(converter):
    result = converter._resolve_license({})
    assert result == {"url": OTHER_LICENSE_URL}


# ---------------------------------------------------------------------------
# subjects (keywords / field of science)
# ---------------------------------------------------------------------------


def test_convert_subjects_splits_keywords_and_field_of_science(converter):
    fos_entry = factories.FieldOfScienceFactory(
        url="http://www.yso.fi/onto/okm-tieteenala/ta113",
        pref_label={"en": "Computer and information sciences"},
        in_scheme="http://www.yso.fi/onto/okm-tieteenala/conceptscheme",
    )
    subjects = [
        {"subject": "climate change"},
        {
            # Already a Metax okm-tieteenala URI - used directly, regardless of label.
            "subject": "Computer sciences",
            "subjectScheme": "Fields of Science and Technology classification",
            "schemeUri": "http://www.yso.fi/onto/okm-tieteenala/conceptscheme",
            "valueUri": "http://www.yso.fi/onto/okm-tieteenala/ta113",
        },
    ]
    keywords, fos = converter._convert_subjects(subjects)
    assert keywords == ["climate change"]
    assert fos == [converter._serialize_refdata(fos_entry)]


def test_convert_subjects_detects_fos_by_oecd_scheme_uri(converter):
    # DataCite's valueUri for FOS subjects typically doesn't distinguish the
    # specific category (often just the static OECD PDF url), so matching
    # falls back to the subject label.
    factories.FieldOfScienceFactory(
        url="http://www.yso.fi/onto/okm-tieteenala/ta113",
        pref_label={"en": "Computer and information sciences"},
    )
    subjects = [
        {
            "subject": "FOS: Computer and information sciences",
            "schemeUri": "http://www.oecd.org/science/inno/38235147.pdf",
            "valueUri": "http://www.oecd.org/science/inno/38235147.pdf",
        }
    ]
    keywords, fos = converter._convert_subjects(subjects)
    assert keywords == []
    assert [f["url"] for f in fos] == ["http://www.yso.fi/onto/okm-tieteenala/ta113"]


def test_convert_subjects_maps_one_oecd_label_to_several_metax_codes(converter):
    # okm-tieteenala splits some OECD FOS categories into several finer
    # national ones, e.g. "Biological sciences" -> 4 separate concepts.
    urls = [
        "http://www.yso.fi/onto/okm-tieteenala/ta1181",
        "http://www.yso.fi/onto/okm-tieteenala/ta1182",
        "http://www.yso.fi/onto/okm-tieteenala/ta1183",
        "http://www.yso.fi/onto/okm-tieteenala/ta1184",
    ]
    for url in urls:
        factories.FieldOfScienceFactory(url=url)

    subjects = [
        {
            "subject": "Biological sciences",
            "subjectScheme": "Fields of Science and Technology (FOS)",
            "schemeUri": "http://www.oecd.org/science/inno/38235147.pdf",
        }
    ]
    keywords, fos = converter._convert_subjects(subjects)
    assert keywords == []
    assert {f["url"] for f in fos} == set(urls)


def test_convert_subjects_keeps_unresolvable_fos_subject_as_keyword(converter):
    subjects = [
        {
            "subject": "Not a real FOS category",
            "subjectScheme": "Fields of Science and Technology (FOS)",
            "schemeUri": "http://www.oecd.org/science/inno/38235147.pdf",
        }
    ]
    keywords, fos = converter._convert_subjects(subjects)
    assert keywords == ["Not a real FOS category"]
    assert fos == []


def test_convert_subjects_ignores_empty_subject(converter):
    keywords, fos = converter._convert_subjects([{"subject": ""}])
    assert keywords == []
    assert fos == []


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "date, expected",
    [
        ("", ""),
        ("2020", "2020-01-01"),
        ("2020-05-01", "2020-05-01"),
        ("2020/05/01", ""),
        ("not-a-date", ""),
    ],
)
def test_fix_date_format(converter, date, expected):
    assert converter._fix_date_format(date) == expected


def test_convert_dates_issued(converter):
    issued, temporal = converter._convert_dates([{"date": "2021-01-02", "dateType": "Issued"}], None)
    assert issued == "2021-01-02"
    assert temporal == []


def test_convert_dates_collected_range(converter):
    issued, temporal = converter._convert_dates(
        [{"date": "2020-01-01/2020-12-31", "dateType": "Collected"}], None
    )
    assert issued is None
    assert temporal == [{"start_date": "2020-01-01", "end_date": "2020-12-31"}]


def test_convert_dates_coverage_single_date(converter):
    issued, temporal = converter._convert_dates([{"date": "2020-06-01", "dateType": "Coverage"}], None)
    assert temporal == [{"start_date": "2020-06-01"}]


def test_convert_dates_falls_back_to_publication_year(converter):
    issued, temporal = converter._convert_dates([], 2019)
    assert issued == "2019-01-01"


def test_convert_dates_no_issued_no_publication_year(converter):
    issued, temporal = converter._convert_dates([], None)
    assert issued is None


def test_convert_dates_deduplicates_identical_temporals(converter):
    issued, temporal = converter._convert_dates(
        [
            {"date": "2020-01-01/2020-12-31", "dateType": "Collected"},
            {"date": "2020-01-01/2020-12-31", "dateType": "Coverage"},
            {"date": "2020-06-01", "dateType": "Coverage"},
            {"date": "2020-06-01", "dateType": "Collected"},
        ],
        None,
    )
    assert temporal == [
        {"start_date": "2020-01-01", "end_date": "2020-12-31"},
        {"start_date": "2020-06-01"},
    ]


# ---------------------------------------------------------------------------
# related identifiers
# ---------------------------------------------------------------------------


def test_convert_related_identifiers_doi_gets_resolvable_url(
    converter, relation_type_reference_data, resource_type_reference_data
):
    result = converter._convert_related_identifiers(
        [
            {
                "relatedIdentifier": "10.5/x",
                "relatedIdentifierType": "DOI",
                "relationType": "Cites",
                "resourceTypeGeneral": "Dataset",
            }
        ]
    )
    entity = result[0]["entity"]
    assert entity["entity_identifier"] == "https://doi.org/10.5/x"
    assert entity["type"]["url"] == "http://uri.suomi.fi/codelist/fairdata/resource_type/code/dataset"
    assert entity["type"]["pref_label"] == {"en": "Dataset", "fi": "Tutkimusaineisto"}
    assert result[0]["relation_type"]["url"] == "http://purl.org/spar/cito/cites"
    assert result[0]["relation_type"]["pref_label"] == {"en": "Cites", "fi": "Viittaa"}


def test_convert_related_identifiers_doi_already_url_is_untouched(converter):
    result = converter._convert_related_identifiers(
        [
            {
                "relatedIdentifier": "https://doi.org/10.5/x",
                "relatedIdentifierType": "DOI",
                "relationType": "Cites",
            }
        ]
    )
    assert result[0]["entity"]["entity_identifier"] == "https://doi.org/10.5/x"


def test_convert_related_identifiers_non_doi_identifier_untouched(converter):
    result = converter._convert_related_identifiers(
        [{"relatedIdentifier": "some-urn", "relatedIdentifierType": "URN", "relationType": "IsCitedBy"}]
    )
    assert result[0]["entity"]["entity_identifier"] == "some-urn"
    assert "type" not in result[0]["entity"]


def test_convert_related_identifiers_falls_back_to_generic_relation_type(converter):
    """relationTypes without a mapping fall back to the generic dcterms:relation url,
    since relation_type is a required field."""
    result = converter._convert_related_identifiers(
        [{"relatedIdentifier": "some-urn", "relatedIdentifierType": "URN", "relationType": "Obsoletes"}]
    )
    assert result[0]["relation_type"] == {"url": "http://purl.org/dc/terms/relation"}


def test_convert_related_identifiers_relation_type_falls_back_when_not_in_refdata(converter):
    result = converter._convert_related_identifiers(
        [{"relatedIdentifier": "some-urn", "relatedIdentifierType": "URN", "relationType": "Cites"}]
    )
    assert result[0]["relation_type"] == {"url": "http://purl.org/spar/cito/cites"}


def test_convert_related_identifiers_skips_type_when_resource_type_unresolved(converter):
    result = converter._convert_related_identifiers(
        [
            {
                "relatedIdentifier": "some-urn",
                "relatedIdentifierType": "URN",
                "relationType": "Cites",
                "resourceTypeGeneral": "Journal",
            }
        ]
    )
    assert "type" not in result[0]["entity"]


# ---------------------------------------------------------------------------
# geo locations
# ---------------------------------------------------------------------------


def test_convert_geo_locations_place_only(converter):
    result = converter._convert_geo_locations([{"geoLocationPlace": "Helsinki"}])
    assert result == [{"geographic_name": "Helsinki"}]


def test_convert_geo_locations_point(converter):
    result = converter._convert_geo_locations(
        [{"geoLocationPoint": {"pointLatitude": 60.2, "pointLongitude": 24.9}}]
    )
    assert result == [
        {
            "custom_wkt": ["POINT(24.9 60.2)"],
            "geolocations": {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [24.9, 60.2]}}
                ],
            },
        }
    ]


def test_convert_geo_locations_box(converter):
    result = converter._convert_geo_locations(
        [
            {
                "geoLocationBox": {
                    "westBoundLongitude": 1,
                    "eastBoundLongitude": 2,
                    "southBoundLatitude": 3,
                    "northBoundLatitude": 4,
                }
            }
        ]
    )
    assert result == [
        {
            "custom_wkt": ["POLYGON((1 3, 2 3, 2 4, 1 4, 1 3))"],
            "geolocations": {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[1, 3], [2, 3], [2, 4], [1, 4], [1, 3]]],
                        },
                    }
                ],
            },
        }
    ]


def test_convert_geo_locations_polygon(converter):
    result = converter._convert_geo_locations(
        [
            {
                "geoLocationPolygon": [
                    {"polygonPoint": {"pointLongitude": 1, "pointLatitude": 2}},
                    {"polygonPoint": {"pointLongitude": 3, "pointLatitude": 4}},
                ]
            }
        ]
    )
    assert result == [
        {
            "custom_wkt": ["POLYGON((1 2 3 4))"],
            "geolocations": {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Polygon", "coordinates": [[[1, 2], [3, 4], [1, 2]]]},
                    }
                ],
            },
        }
    ]


def test_convert_geo_locations_skips_empty_entries(converter):
    assert converter._convert_geo_locations([{}]) == []


# ---------------------------------------------------------------------------
# funding
# ---------------------------------------------------------------------------


def test_convert_funding_uses_award_title(converter):
    result = converter._convert_funding(
        [
            {
                "funderName": "Research Council",
                "funderIdentifier": "https://example.com/funder/1",
                "awardTitle": "Great Project",
                "awardNumber": "123",
                "awardUri": "https://example.com/award/123",
            }
        ]
    )
    assert result == [
        {
            "title": {"en": "Great Project"},
            "project_identifier": "https://example.com/award/123",
            "participating_organizations": [
                {"pref_label": {"en": "Research Council"}, "url": "https://example.com/funder/1"}
            ],
            "funding": [
                {
                    "funder": {
                        "organization": {
                            "pref_label": {"en": "Research Council"},
                            "url": "https://example.com/funder/1",
                        }
                    },
                    "funding_identifier": "123",
                }
            ],
        }
    ]


def test_convert_funding_falls_back_to_award_number_as_title(converter):
    result = converter._convert_funding([{"funderName": "Funder", "awardNumber": "42"}])
    assert result[0]["title"] == {"en": "42"}
    assert "url" not in result[0]["participating_organizations"][0]


def test_convert_funding_ror_identifier_sets_in_scheme(converter):
    result = converter._convert_funding(
        [
            {
                "funderName": "Research Council",
                "funderIdentifier": "https://ror.org/123",
                "funderIdentifierType": "ROR",
            }
        ]
    )
    org = result[0]["participating_organizations"][0]
    assert org == {
        "pref_label": {"en": "Research Council"},
        "url": "https://ror.org/123",
        "in_scheme": "http://uri.suomi.fi/codelist/fairdata/organization",
    }


def test_convert_funding_without_funder_name_or_identifier(converter):
    result = converter._convert_funding([{"awardTitle": "Untitled award"}])
    assert result == [
        {
            "title": {"en": "Untitled award"},
            "participating_organizations": [],
            "funding": [{"funder": {}}],
        }
    ]


# ---------------------------------------------------------------------------
# actors
# ---------------------------------------------------------------------------


def test_convert_actor_person_builds_full_name_and_orcid(converter):
    actor = converter._convert_actor(
        {
            "givenName": "Ada",
            "familyName": "Lovelace",
            "nameIdentifiers": [
                {"nameIdentifier": "0000-0000-0000-0000", "nameIdentifierScheme": "ORCID"}
            ],
        },
        ["creator"],
    )
    assert actor["roles"] == ["creator"]
    assert actor["person"] == {"name": "Ada Lovelace", "external_identifier": "0000-0000-0000-0000"}


def test_convert_actor_person_with_affiliation(converter):
    actor = converter._convert_actor(
        {
            "name": "Grace Hopper",
            "affiliation": [
                {
                    "name": "Some University",
                    "affiliationIdentifier": "https://ror.org/12345",
                    "affiliationIdentifierScheme": "ROR",
                }
            ],
        },
        ["creator"],
    )
    assert actor["organization"] == {
        "pref_label": {"en": "Some University"},
        "url": "https://ror.org/12345",
        "in_scheme": "http://uri.suomi.fi/codelist/fairdata/organization",
    }

def test_convert_actor_person_with_affiliation_str(converter):
    actor = converter._convert_actor(
        {
            "name": "Grace Hopper",
            "affiliation": ["Some University"],
        },
        ["creator"],
    )
    assert actor["organization"] == {
        "pref_label": {"en": "Some University"},
    }



def test_convert_actor_organizational_with_ror(converter):
    actor = converter._convert_actor(
        {
            "name": "Some Institute",
            "nameType": "Organizational",
            "nameIdentifiers": [
                {"nameIdentifier": "https://ror.org/98765", "nameIdentifierScheme": "ROR"}
            ],
        },
        ["creator"],
    )
    assert "person" not in actor
    assert actor["organization"]["pref_label"] == {"en": "Some Institute"}
    assert actor["organization"]["url"] == "https://ror.org/98765"


def test_convert_actors_merges_duplicate_person_across_roles(converter):
    creators = [{"name": "Ada Lovelace", "nameType": "Personal"}]
    contributors = [{"name": "Ada Lovelace", "nameType": "Personal", "contributorType": "DataCurator"}]
    actors = converter._convert_actors(creators, contributors, None)
    assert len(actors) == 1
    assert sorted(actors[0]["roles"]) == ["creator", "curator"]


def test_convert_actors_publisher_as_string(converter):
    actors = converter._convert_actors([], [], "Publishing House")
    assert actors == [{"roles": ["publisher"], "organization": {"pref_label": {"en": "Publishing House"}}}]


def test_convert_actors_publisher_as_dict_with_ror(converter):
    publisher = {
        "name": "Publishing House",
        "publisherIdentifier": "https://ror.org/111",
        "publisherIdentifierScheme": "ROR",
    }
    actors = converter._convert_actors([], [], publisher)
    assert actors[0]["organization"]["url"] == "https://ror.org/111"
    assert actors[0]["organization"]["in_scheme"] == "http://uri.suomi.fi/codelist/fairdata/organization"


def test_convert_actors_skips_registration_agency_contributors(converter):
    contributors = [{"name": "DataCite", "contributorType": "RegistrationAgency"}]
    actors = converter._convert_actors([], contributors, None)
    assert actors == []


def test_convert_actors_maps_known_contributor_types(converter):
    contributors = [{"name": "Curator Person", "contributorType": "DataCurator"}]
    actors = converter._convert_actors([], contributors, None)
    assert actors[0]["roles"] == ["curator"]
