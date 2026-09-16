import datetime
import logging

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils.http import http_date
from apps.core.models.catalog_record.related import DatasetActor
from apps.core.models.catalog_record.related import RemoteResource
from apps.core.models.data_services import DataService
from apps.core.views.dataset_filters import DatasetFilter
from tests.utils import assert_nested_subdict

from apps.core import factories
from apps.core.models.catalog_record.dataset import Dataset

logger = logging.getLogger(__name__)

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


@pytest.fixture
def ida_dataset(data_catalog, reference_data):
    ida_storage = factories.FileStorageFactory(storage_service="ida", csc_project="project")
    dataset = factories.DatasetFactory(data_catalog=data_catalog)
    factories.FileSetFactory(dataset=dataset, storage=ida_storage)
    return dataset


@pytest.fixture
def ida_dataset_other(data_catalog, reference_data):
    ida_storage = factories.FileStorageFactory(storage_service="ida", csc_project="other_project")
    dataset = factories.DatasetFactory(data_catalog=data_catalog)
    factories.FileSetFactory(dataset=dataset, storage=ida_storage)
    return dataset


@pytest.fixture
def pas_dataset(data_catalog, reference_data):
    pas_storage = factories.FileStorageFactory(storage_service="pas", csc_project="project")
    dataset = factories.DatasetFactory(data_catalog=data_catalog)
    factories.FileSetFactory(dataset=dataset, storage=pas_storage)
    return dataset


def test_filter_pid(
    admin_client, dataset_a_json, dataset_b_json, datacatalog_harvested_json, reference_data
):
    dataset_a_json["generate_pid_on_publish"] = None
    dataset_b_json["generate_pid_on_publish"] = None
    dataset_a_json["persistent_identifier"] = "some_pid"
    dataset_b_json["persistent_identifier"] = "other_pid"
    dataset_a_json["data_catalog"] = datacatalog_harvested_json["id"]
    dataset_b_json["data_catalog"] = datacatalog_harvested_json["id"]
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201, res.data
    res = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    assert res.status_code == 201
    res = admin_client.get("/v3/datasets?persistent_identifier=some_pid")
    assert res.data["count"] == 1


def test_search_pid(
    admin_client, dataset_a_json, dataset_b_json, datacatalog_harvested_json, reference_data
):
    dataset_a_json["generate_pid_on_publish"] = None
    dataset_b_json["generate_pid_on_publish"] = None
    dataset_a_json["persistent_identifier"] = "some_pid"
    dataset_b_json["persistent_identifier"] = "anotherpid"
    dataset_a_json["data_catalog"] = datacatalog_harvested_json["id"]
    dataset_b_json["data_catalog"] = datacatalog_harvested_json["id"]
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201
    res = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    assert res.status_code == 201
    res = admin_client.get("/v3/datasets?search=some_pid")
    assert res.data["count"] == 1


def test_search_phrase(admin_client, dataset_a_json, dataset_b_json, data_catalog, reference_data):
    dataset_a_json["title"] = {"en": "Testidatasetti X has a title x y"}
    dataset_b_json["title"] = {"en": "Testidatasetti Y has a title x y"}
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201
    res = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    assert res.status_code == 201
    res = admin_client.get("/v3/datasets?search=testidatasetti x has")
    assert res.data["count"] == 2
    res = admin_client.get('/v3/datasets?search="testidatasetti x has"')
    assert res.data["count"] == 1


def test_aggregation_and_filters(
    admin_client, dataset_a_json, dataset_b_json, dataset_c_json, data_catalog, reference_data
):
    admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    admin_client.post("/v3/datasets", dataset_c_json, content_type="application/json")
    res = admin_client.get("/v3/datasets")
    assert res.data["count"] == 3

    res = admin_client.get("/v3/datasets/aggregates?filter_language=en")
    assert res.data != None
    assert sorted(res.data.keys()) == [
        "access_type",
        "creator",
        "data_catalog",
        "field_of_science",
        "file_type",
        "infrastructure",
        "keyword",
        "organization",
        "project",
    ]
    aggregates = res.data

    for aggregate in aggregates.values():
        if len(aggregate["hits"]):
            value = (
                aggregate["hits"][0]["value"].get("fi")
                or aggregate["hits"][0]["value"].get("en")
                or aggregate["hits"][0]["value"].get("und")
            )
            count = aggregate["hits"][0]["count"]
            res = admin_client.get(
                f"/v3/datasets?{aggregate['query_parameter']}={value}&filter_language=en"
            )
            assert res.data["count"] == count


@pytest.mark.parametrize(
    "facet, unfiltered_value, filtered_value, facet_search_param",
    [
        (
            "organization",
            {"value": {"en": "publisher org"}, "count": 1},
            {"value": {"en": "creator org"}, "count": 1},
            "organization_facet_search=cre",
        ),
        (
            "keyword",
            {"value": {"en": "keyword"}, "count": 1},
            {"value": {"en": "another_keyword"}, "count": 1},
            "keyword_facet_search=an",
        ),
    ],
)
def test_aggregate_search(
    admin_client,
    data_catalog,
    reference_data,
    dataset_a_json,
    facet,
    unfiltered_value,
    filtered_value,
    facet_search_param,
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "publisher org"}}, "roles": ["publisher"]},
        {"organization": {"pref_label": {"en": "creator org"}}, "roles": ["creator"]},
    ]

    dataset_a_json["keyword"] = ["keyword", "another_keyword"]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = "/v3/datasets/aggregates?filter_language=en"
    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200

    unfiltered_hits = aggregate_res.data.get(facet).get("hits")
    assert filtered_value in unfiltered_hits
    assert unfiltered_value in unfiltered_hits

    facet_search_res = admin_client.get(f"{aggregate_path}&{facet_search_param}")
    assert aggregate_res.status_code == 200

    filtered_hits = facet_search_res.data.get(facet).get("hits")
    assert filtered_value in filtered_hits
    assert unfiltered_value not in filtered_hits


# The result should be the same with or without the equal sign when the facet
# search key is provided without a value:
@pytest.mark.parametrize(
    "facet_search_param, facet, result1, result2",
    [
        (
            "organization_facet_search=",
            "organization",
            {"value": {"en": "publisher org"}, "count": 1},
            {"value": {"en": "creator org"}, "count": 1},
        ),
        (
            "organization_facet_search",
            "organization",
            {"value": {"en": "publisher org"}, "count": 1},
            {"value": {"en": "creator org"}, "count": 1},
        ),
    ],
)
def test_aggregate_search_with_empty_value(
    admin_client,
    data_catalog,
    reference_data,
    dataset_a_json,
    facet_search_param,
    facet,
    result1,
    result2,
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "publisher org"}}, "roles": ["publisher"]},
        {"organization": {"pref_label": {"en": "creator org"}}, "roles": ["creator"]},
    ]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&{facet_search_param}"

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200

    hits = aggregate_res.data.get(facet).get("hits")
    assert result1 in hits
    assert result2 in hits


@pytest.mark.parametrize(
    "facet, facet_search_param",
    [("organization", "organization_facet_search=aal"), ("keyword", "keyword_facet_search=aal")],
)
def test_aggregate_search_with_no_hits(
    admin_client,
    data_catalog,
    reference_data,
    dataset_a_json,
    facet,
    facet_search_param,
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "publisher org"}}, "roles": ["publisher"]},
        {"organization": {"pref_label": {"en": "creator org"}}, "roles": ["creator"]},
    ]

    dataset_a_json["keyword"] = ["keyword", "another_keyword"]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&{facet_search_param}"

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200

    hits = aggregate_res.data.get(facet).get("hits")
    assert hits == []


def test_aggregate_search_with_wrong_query_parameter(admin_client, data_catalog, reference_data):
    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&organization_filter=aal"

    res = admin_client.get(aggregate_path)
    assert res.status_code == 400
    assert res.data == {"organization_filter": "Unknown query parameter"}


def test_aggregate_multiple_facet_search_parameters_error(
    admin_client,
    data_catalog,
    reference_data,
):
    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&organization_facet_search=aal&keyword_facet_search=an"
    res = admin_client.get(aggregate_path)

    error_response = {
        "non_field_errors": [
            "Only one of fields 'creator_facet_search', 'field_of_science_facet_search', 'keyword_facet_search', "
            "'organization_facet_search', 'project_facet_search' is allowed."
        ]
    }

    assert res.status_code == 400
    assert res.data == error_response


@pytest.mark.parametrize(
    "facet, aggregation_param, result1, result2",
    [
        (
            "organization",
            "facet_organization=test+org",
            {"value": {"en": "test org"}, "count": 1},
            {"value": {"en": "test org"}, "count": 0},
        ),
        (
            "access_type",
            "facet_access_type=Open",
            {"value": {"en": "Open"}, "count": 1},
            {"value": {"en": "Open"}, "count": 0},
        ),
    ],
)
def test_aggregate_no_matching_datasets(
    admin_client,
    data_catalog,
    reference_data,
    dataset_a_json,
    facet,
    aggregation_param,
    result1,
    result2,
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "test org"}}, "roles": ["publisher", "creator"]},
    ]

    dataset_a_json["access_rights"] = {
        "access_type": {"url": "http://uri.suomi.fi/codelist/fairdata/access_type/code/open"},
        "license": [{"url": "http://uri.suomi.fi/codelist/fairdata/license/code/CC0-1.0"}],
    }

    dataset_a_json["temporal"] = [{"start_date": "2023-09-20", "end_date": "2023-11-25"}]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&{aggregation_param}"
    filtered_aggregate_res = admin_client.get(aggregate_path)
    assert filtered_aggregate_res.status_code == 200

    assert result1 in filtered_aggregate_res.data.get(facet).get("hits")
    assert result2 not in filtered_aggregate_res.data.get(facet).get("hits")

    filtered_aggregate_with_temporal_res = admin_client.get(
        f"{aggregate_path}&temporal__end_date=2022-12-31"
    )
    assert filtered_aggregate_with_temporal_res.status_code == 200

    hits = filtered_aggregate_with_temporal_res.data.get(facet).get("hits")
    assert result1 not in hits
    assert result2 in hits


def test_aggregate_filtering_multiple_facets(
    admin_client, data_catalog, reference_data, dataset_a_json
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "test org"}}, "roles": ["publisher", "creator"]},
    ]

    dataset_a_json["field_of_science"] = [
        {"url": "http://www.yso.fi/onto/okm-tieteenala/ta111"},
    ]

    dataset_a_json["keyword"] = ["geosciences"]

    post_res_a = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res_a.status_code == 201

    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&facet_organization=test+org&facet_field_of_science=Mathematics"

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200
    assert {"value": {"en": "test org"}, "count": 1} in aggregate_res.data.get("organization").get(
        "hits"
    )
    assert {"value": {"en": "Mathematics"}, "count": 1} in aggregate_res.data.get(
        "field_of_science"
    ).get("hits")

    aggregate_path += "&facet_keyword=physics"

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200
    assert {"value": {"en": "test org"}, "count": 0} in aggregate_res.data.get("organization").get(
        "hits"
    )
    assert {"value": {"en": "Mathematics"}, "count": 0} in aggregate_res.data.get(
        "field_of_science"
    ).get("hits")
    assert {"value": {"en": "physics"}, "count": 0} in aggregate_res.data.get("keyword").get(
        "hits"
    )


def test_aggregate_filtering_with_logical_or(
    admin_client, data_catalog, reference_data, dataset_a_json
):
    dataset_a_json["keyword"] = ["mathematics"]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = (
        f"/v3/datasets/aggregates?filter_language=en&facet_keyword=mathematics,physics"
    )

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200
    assert {"value": {"en": "mathematics"}, "count": 1} in aggregate_res.data.get("keyword").get(
        "hits"
    )
    assert {"value": {"en": "physics"}, "count": 1} not in aggregate_res.data.get("keyword").get(
        "hits"
    )
    assert len(aggregate_res.data.get("keyword").get("hits")) == 1


def test_aggregate_filtering_with_logical_or_no_matching_datasets(
    admin_client, data_catalog, reference_data, dataset_a_json
):
    dataset_a_json["keyword"] = ["mathematics"]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = f'/v3/datasets/aggregates?filter_language=en&facet_keyword="geosciences, mathematics and physics",physics'

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200
    assert {
        "value": {"en": "geosciences, mathematics and physics"},
        "count": 0,
    } in aggregate_res.data.get("keyword").get("hits")
    assert {"value": {"en": "physics"}, "count": 0} in aggregate_res.data.get("keyword").get(
        "hits"
    )
    assert len(aggregate_res.data.get("keyword").get("hits")) == 2


def test_aggregate_filtering_multiple_values_for_single_facet(
    admin_client, data_catalog, reference_data, dataset_a_json
):
    dataset_a_json["actors"] = [
        {"organization": {"pref_label": {"en": "creator org"}}, "roles": ["creator"]},
        {"organization": {"pref_label": {"en": "publisher org"}}, "roles": ["publisher"]},
    ]

    post_res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert post_res.status_code == 201

    aggregate_path = f"/v3/datasets/aggregates?filter_language=en&facet_organization=creator+org&facet_organization=publisher+org"

    aggregate_res = admin_client.get(aggregate_path)
    assert aggregate_res.status_code == 200
    assert {"value": {"en": "creator org"}, "count": 1} in aggregate_res.data.get(
        "organization"
    ).get("hits")
    assert {"value": {"en": "publisher org"}, "count": 1} in aggregate_res.data.get(
        "organization"
    ).get("hits")
    assert len(aggregate_res.data.get("organization").get("hits")) == 2


def test_aggregation_soft_deleted_actor(
    admin_client, dataset_a_json, data_catalog, reference_data
):
    dataset_a_json["actors"] = [
        {
            "roles": ["creator", "publisher"],
            "organization": {"pref_label": {"en": "Organization"}},
        },
        {"roles": ["creator"], "organization": {"pref_label": {"en": "OtherOrganization"}}},
    ]
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201
    dataset_id = res.data["id"]
    assert DatasetActor.all_objects.count() == 2

    # DatasetActor uses soft delete when removing actor
    actors_json = {
        "actors": [
            {
                "roles": ["creator", "publisher"],
                "organization": {"pref_label": {"en": "Organization"}},
            }
        ]
    }
    res = admin_client.patch(
        f"/v3/datasets/{dataset_id}", actors_json, content_type="application/json"
    )
    assert res.status_code == 200, res.data
    assert DatasetActor.all_objects.count() == 1
    assert DatasetActor.available_objects.count() == 1

    # Aggregates should not return soft deleted DatasetActor organizations
    res = admin_client.get("/v3/datasets/aggregates?filter_language=en")
    assert res.status_code == 200
    hits_en = [hit["value"]["en"] for hit in res.data["creator"]["hits"] if "en" in hit["value"]]
    assert hits_en == ["Organization"]


def test_aggregation_query_params(user_client):
    factories.PublishedDatasetFactory(title={"en": "apples"}, keyword=["fruit"])
    factories.PublishedDatasetFactory(title={"en": "bananas"}, keyword=["fruit"])
    from io import StringIO
    from django.core.management import call_command

    out = StringIO()
    err = StringIO()
    call_command("index_datasets", stdout=out, stderr=err)
    assert err.getvalue() == ""
    assert "datasets indexed" in out.getvalue()

    # No params, includes all published datasets
    res = user_client.get("/v3/datasets/aggregates?filter_language=en")
    assert res.status_code == 200
    assert res.data["keyword"]["hits"] == [{"value": {"en": "fruit"}, "count": 2}]

    # Includes only results matching dataset filtering query params
    res = user_client.get("/v3/datasets/aggregates?filter_language=en&title=apple")
    assert res.status_code == 200
    assert res.data["keyword"]["hits"] == [{"value": {"en": "fruit"}, "count": 1}]


def test_aggregation_query_params_invalid(user_client):
    res = user_client.get("/v3/datasets/aggregates?filter_language=en&schtitle=apple")
    assert res.status_code == 400
    assert res.json() == {"schtitle": "Unknown query parameter"}


def test_aggregation_expand_data_services(admin_client):
    daas_catalog = factories.DataCatalogFactory(
        id="urn:nbn:fi:att:data-catalog-daas",
        title={"en": "Dataset as a Service datasets", "fi": "Dataset as a Service datasets"},
        allow_remote_resources=True,
        storage_services=[],
        allowed_pid_types=["DOI"],
    )
    other_catalog = factories.DataCatalogFactory(
        id="urn:nbn:fi:att:data-catalog-other",
        title={"en": "Other catalog", "fi": "Other catalog"},
        allow_remote_resources=True,
        storage_services=[],
        allowed_pid_types=["DOI"],
    )
    data_service_a = DataService.objects.create(
        id="LUMI-AIF",
        catalog=daas_catalog,
        pref_label={"en": "LUMI-AIF", "fi": "LUMI-AIF"},
    )
    data_service_b = DataService.objects.create(
        id="Allas",
        catalog=other_catalog,
        pref_label={"en": "Allas", "fi": "Allas"},
    )

    use_category = factories.UseCategoryFactory()
    dataset_a = factories.PublishedDatasetFactory(data_catalog=daas_catalog)
    dataset_b = factories.PublishedDatasetFactory(data_catalog=other_catalog)
    RemoteResource.objects.create(
        dataset=dataset_a,
        title={"en": "Resource A"},
        use_category=use_category,
        data_service=data_service_a,
    )
    RemoteResource.objects.create(
        dataset=dataset_b,
        title={"en": "Resource B"},
        use_category=use_category,
        data_service=data_service_b,
    )
    dataset_a.update_index()
    dataset_b.update_index()

    res = admin_client.get("/v3/datasets/aggregates?filter_language=en&expand_data_services=true")
    assert res.status_code == 200
    daas_catalog_hit = next(
        hit
        for hit in res.data["data_catalog"]["hits"]
        if hit["value"]["en"] == "Dataset as a Service datasets"
    )
    assert {"value": {"en": "LUMI-AIF"}, "count": 1} in daas_catalog_hit["data_service"]
    assert {"value": {"en": "Allas"}, "count": 1} not in daas_catalog_hit["data_service"]


def test_list_datasets_with_ordering(
    admin_client, dataset_a_json, dataset_b_json, data_catalog, reference_data
):
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201
    dataset_a_id = res.data["id"]
    dataset_a_pid = res.data["persistent_identifier"]
    res = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    assert res.status_code == 201
    dataset_a_json["persistent_identifier"] = dataset_a_pid
    res = admin_client.put(
        f"/v3/datasets/{dataset_a_id}",
        dataset_a_json,
        content_type="application/json",
    )
    assert res.status_code == 200, res.data
    res = admin_client.get("/v3/datasets?ordering=created")
    assert_nested_subdict(
        {0: dataset_a_json, 1: dataset_b_json},
        dict(enumerate((res.data["results"]))),
        ignore=["generate_pid_on_publish"],
    )

    res = admin_client.get("/v3/datasets?ordering=modified")
    assert_nested_subdict(
        {0: dataset_b_json, 1: dataset_a_json},
        dict(enumerate((res.data["results"]))),
        ignore=["generate_pid_on_publish"],
    )


@pytest.mark.usefixtures("data_catalog", "reference_data")
def test_list_datasets_with_preservation_status_label_ordering(admin_client):
    dataset_a = factories.DatasetFactory(
        preservation=factories.PreservationFactory(status_label="interrupted")
    )
    dataset_b = factories.DatasetFactory(
        preservation=factories.PreservationFactory(status_label="rejected")
    )
    dataset_c = factories.DatasetFactory()
    dataset_d = factories.DatasetFactory(
        preservation=factories.PreservationFactory(status_label="waiting_for_approval")
    )
    dataset_e = factories.DatasetFactory(
        preservation=factories.PreservationFactory(status_label="ready_for_processing")
    )


    first_id = str(dataset_a.id)
    second_id = str(dataset_c.id)
    third_id = str(dataset_e.id)
    fourth_id = str(dataset_b.id)
    fifth_id = str(dataset_d.id)

    # Retrieve datasets in ascending order by status label. Results are sorted alphabetically.
    # Datasets without preservation data default to 'ready_for_processing'.
    res = admin_client.get("/v3/datasets?ordering=preservation__status_label")
    results = res.data["results"]

    assert results[0]["id"] == first_id

    # Second and third results
    # (explicit 'ready_for_processing' and empty preservation defaulting to 'ready_for_processing')
    # can be in either order
    assert results[1]["id"] in [second_id, third_id]
    assert results[2]["id"] in [second_id, third_id]

    assert results[3]["id"] == fourth_id
    assert results[4]["id"] == fifth_id

    # Retrieve datasets in descending order
    res = admin_client.get("/v3/datasets?ordering=-preservation__status_label")
    results = res.data["results"]

    assert results[4]["id"] == first_id

    # Second and third results (explicit 'ready_for_processing' and empty preservation) can
    # be in either order
    assert results[3]["id"] in [second_id, third_id]
    assert results[2]["id"] in [second_id, third_id]

    assert results[1]["id"] == fourth_id
    assert results[0]["id"] == fifth_id


def test_list_datasets_with_if_modified_since_header(
    admin_client, dataset_a_json, dataset_b_json, data_catalog, reference_data
):
    res_a = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")

    res_b = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")

    modified_since_time = http_date(datetime.datetime.now(datetime.timezone.utc).timestamp())
    modified_a = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=12)
    modified_b = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12)
    print(f"{modified_since_time=}")
    print(f"modified_a={modified_a}")
    print(f"modified_b={modified_b}")

    dataset_a_id = res_a.data.get("id")
    dataset_b_id = res_b.data.get("id")

    dataset_a = Dataset.objects.get(id=dataset_a_id)
    dataset_b = Dataset.objects.get(id=dataset_b_id)

    Dataset.objects.filter(id=dataset_a.id).update(modified=modified_a)

    Dataset.objects.filter(id=dataset_b.id).update(modified=modified_b)

    res = admin_client.get(
        "/v3/datasets", content_type="application/json", HTTP_IF_MODIFIED_SINCE=modified_since_time
    )
    assert_nested_subdict(
        {0: dataset_a_json},
        dict(enumerate((res.data["results"]))),
        ignore=["generate_pid_on_publish"],
    )


def test_list_datasets_with_bad_if_modified_since_header(
    admin_client, dataset_a_json, dataset_b_json, data_catalog, reference_data
):
    admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")

    modified_since_time = "not good"

    res = admin_client.get(
        "/v3/datasets", content_type="application/json", HTTP_IF_MODIFIED_SINCE=modified_since_time
    )
    assert res.status_code == 400
    assert res.json() == {
        "headers": {
            "If-Modified-Since": "Bad value. If-Modified-Since supports only RFC 2822 datetime format."
        }
    }


def test_owned_dataset(
    admin_client, user_client, dataset_a_json, dataset_b_json, data_catalog, reference_data
):
    """End-user cannot use custom metadata owner values."""
    dataset_a_json["state"] = "published"
    dataset_b_json["state"] = "published"
    dataset_b_json["actors"] = [
        {"roles": ["creator", "publisher"], "organization": {"pref_label": {"en": "org"}}}
    ]
    res = admin_client.post("/v3/datasets", dataset_b_json, content_type="application/json")
    assert res.status_code == 201
    res = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    dataset_id = res.data["id"]
    assert res.status_code == 201

    res = user_client.get(
        "/v3/datasets?only_owned_or_shared=false", content_type="application/json"
    )
    assert res.status_code == 200
    assert res.data["count"] == 2

    res = user_client.get(
        "/v3/datasets?only_owned_or_shared=true", content_type="application/json"
    )
    assert res.status_code == 200
    assert res.data["count"] == 1
    assert res.data["results"][0]["id"] == dataset_id


def test_exclude_owned_or_shared(
    admin_client,
    admin_org_user,
    admin_org_user_client,
    dataset_with_admin_org,
    dataset_a_json,
    data_catalog,
    reference_data,
):
    """Datasets where user is owner/editor/csc member are excluded, admin_organization-only kept."""
    # Create a dataset owned by admin_org_user
    dataset_a_json["metadata_owner"] = {
        "user": "admin_org_user",
        "organization": "test_organization",
        "admin_organization": "test_org",
    }
    res = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert res.status_code == 201, res.data
    owned_dataset_id = res.data["id"]

    # Sanity check: without the filter, both datasets are visible
    res = admin_org_user_client.get(
        "/v3/datasets?pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    all_ids = {d["id"] for d in res.data}
    assert owned_dataset_id in all_ids
    assert dataset_with_admin_org["id"] in all_ids

    # With exclude_owned_or_shared=true, dataset where user is owner should be excluded
    res = admin_org_user_client.get(
        "/v3/datasets?exclude_owned_or_shared=true&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    filtered_ids = {d["id"] for d in res.data}
    assert owned_dataset_id not in filtered_ids
    assert filtered_ids == {dataset_with_admin_org["id"]}


def test_filter_by_storage_service(admin_client, ida_dataset, ida_dataset_other, pas_dataset):
    res = admin_client.get(
        "/v3/datasets?storage_services=ida&pagination=false", content_type="application/json"
    )
    assert {d["id"] for d in res.data} == {str(ida_dataset.id), str(ida_dataset_other.id)}

    res = admin_client.get(
        "/v3/datasets?storage_services=pas&pagination=false", content_type="application/json"
    )
    assert {d["id"] for d in res.data} == {str(pas_dataset.id)}

    res = admin_client.get(
        "/v3/datasets?storage_services=ida,pas&pagination=false", content_type="application/json"
    )
    assert {d["id"] for d in res.data} == {
        str(pas_dataset.id),
        str(ida_dataset.id),
        str(ida_dataset_other.id),
    }


def test_filter_by_csc_project(admin_client, ida_dataset, ida_dataset_other, pas_dataset):
    res = admin_client.get(
        "/v3/datasets?csc_projects=project&pagination=false", content_type="application/json"
    )
    assert {d["id"] for d in res.data} == {str(ida_dataset.id), str(pas_dataset.id)}

    res = admin_client.get(
        "/v3/datasets?csc_projects=other_project&pagination=false", content_type="application/json"
    )
    assert {d["id"] for d in res.data} == {str(ida_dataset_other.id)}

    res = admin_client.get(
        "/v3/datasets?csc_projects=project,other_project&pagination=false",
        content_type="application/json",
    )
    assert {d["id"] for d in res.data} == {
        str(pas_dataset.id),
        str(ida_dataset.id),
        str(ida_dataset_other.id),
    }


def test_filter_by_has_files(
    admin_client, dataset_a, dataset_with_files, data_catalog, reference_data
):
    res = admin_client.get(
        "/v3/datasets?has_files=false&pagination=false", content_type="application/json"
    )
    assert [d["id"] for d in res.data] == [dataset_a.dataset_id]
    res = admin_client.get(
        "/v3/datasets?has_files=true&pagination=false", content_type="application/json"
    )
    assert [d["id"] for d in res.data] == [str(dataset_with_files.id)]


def test_filter_by_organization_name(admin_client, dataset_a, data_catalog, reference_data):
    main_org = factories.OrganizationFactory(pref_label={"en": "Mainorg"})
    sub_org = factories.OrganizationFactory(pref_label={"en": "Suborg"}, parent=main_org)
    sub_sub_org = factories.OrganizationFactory(pref_label={"en": "Subsuborg"}, parent=sub_org)
    actor = factories.DatasetActorFactory(organization=sub_sub_org)
    dataset = factories.DatasetFactory()
    dataset.actors.set([actor])
    res = admin_client.get(
        "/v3/datasets?actors__organization__pref_label=Subsuborg&pagination=false",
        content_type="application/json",
    )
    assert [d["id"] for d in res.data] == [str(dataset.id)]

    res = admin_client.get(
        "/v3/datasets?actors__organization__pref_label=Suborg&pagination=false",
        content_type="application/json",
    )
    assert [d["id"] for d in res.data] == [str(dataset.id)]

    res = admin_client.get(
        "/v3/datasets?actors__organization__pref_label=Mainorg&pagination=false",
        content_type="application/json",
    )
    assert [d["id"] for d in res.data] == [str(dataset.id)]


def test_filter_by_id(admin_client, dataset_a, dataset_b, dataset_c):
    dataset_id = str(Dataset.objects.first().id)

    res = admin_client.get(
        f"/v3/datasets?id={dataset_id}&pagination=false", content_type="application/json"
    )
    assert res.status_code == 200
    assert len(res.data) == 1
    assert res.data[0]["id"] == dataset_id


def test_filter_by_invalid_id(admin_client):
    res = admin_client.get("/v3/datasets?id=123&pagination=false", content_type="application/json")
    assert res.status_code == 400
    assert res.json() == {"id": "Dataset identifiers must be valid UUIDs. Invalid IDs: ['123']"}


def test_filter_by_multiple_ids(admin_client, dataset_a, dataset_b, dataset_c):
    ids = sorted([str(d.id) for d in Dataset.objects.all()[:2]])
    res = admin_client.get(
        f"/v3/datasets?id={','.join(ids)}&pagination=false", content_type="application/json"
    )
    assert res.status_code == 200
    assert len(res.data) == 2
    assert sorted([d["id"] for d in res.data]) == ids


def test_filter_by_metadata_owner_organization(admin_client, data_catalog, reference_data):
    """Test filtering datasets by metadata owner organization."""
    # Create datasets with different metadata owner organizations
    dataset1 = factories.DatasetFactory(metadata_owner__organization="org1")
    dataset2 = factories.DatasetFactory(metadata_owner__organization="org2")

    # Test single organization filter
    res = admin_client.get(
        "/v3/datasets?metadata_owner__organization=org1&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset1.id)}

    # Test multiple organizations in one group (OR condition)
    res = admin_client.get(
        "/v3/datasets?metadata_owner__organization=org1,org2&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset1.id), str(dataset2.id)}

    # Test no match for non-exact organization name
    res = admin_client.get(
        "/v3/datasets?metadata_owner__organization=org&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert len(res.data) == 0

    # Test case sensitive match (should not match)
    res = admin_client.get(
        "/v3/datasets?metadata_owner__organization=ORG1&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert len(res.data) == 0


def test_filter_by_metadata_owner_organization_multiple_groups(
    admin_client, data_catalog, reference_data
):
    """Test filtering datasets by metadata owner organization with multiple filter groups."""
    # Create datasets with different metadata owner organizations
    dataset1 = factories.DatasetFactory(metadata_owner__organization="org1")
    factories.DatasetFactory(metadata_owner__organization="org2")
    factories.DatasetFactory(metadata_owner__organization="org3")

    # Test multiple filter groups (AND condition between groups)
    res = admin_client.get(
        "/v3/datasets?metadata_owner__organization=org1,org2&metadata_owner__organization=org1,org3&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset1.id)}


def test_filter_by_remote_resource_data_service(admin_client):
    daas_catalog = factories.DataCatalogFactory(
        id="urn:nbn:fi:att:data-catalog-daas",
        allow_remote_resources=True,
        storage_services=[],
        allowed_pid_types=["DOI"],
    )
    service_lumi = DataService.objects.create(
        id="LUMI-AIF",
        catalog=daas_catalog,
        pref_label={"en": "LUMI-AIF", "fi": "LUMI-AIF"},
    )
    service_allas = DataService.objects.create(
        id="Allas",
        catalog=daas_catalog,
        pref_label={"en": "Allas", "fi": "Allas"},
    )
    use_category = factories.UseCategoryFactory()
    dataset_lumi = factories.PublishedDatasetFactory(data_catalog=daas_catalog)
    dataset_allas = factories.PublishedDatasetFactory(data_catalog=daas_catalog)
    RemoteResource.objects.create(
        dataset=dataset_lumi,
        title={"en": "LUMI resource"},
        use_category=use_category,
        data_service=service_lumi,
    )
    RemoteResource.objects.create(
        dataset=dataset_allas,
        title={"en": "Allas resource"},
        use_category=use_category,
        data_service=service_allas,
    )

    res = admin_client.get(
        "/v3/datasets?remote_resources__data_service=LUMI-AIF&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset_lumi.id)}


def test_filter_by_remote_resource_data_service_multiple_values(admin_client):
    daas_catalog = factories.DataCatalogFactory(
        id="urn:nbn:fi:att:data-catalog-daas",
        allow_remote_resources=True,
        storage_services=[],
        allowed_pid_types=["DOI"],
    )
    service_lumi = DataService.objects.create(
        id="LUMI-AIF",
        catalog=daas_catalog,
        pref_label={"en": "LUMI-AIF", "fi": "LUMI-AIF"},
    )
    service_allas = DataService.objects.create(
        id="Allas",
        catalog=daas_catalog,
        pref_label={"en": "Allas", "fi": "Allas"},
    )
    use_category = factories.UseCategoryFactory()
    dataset_lumi = factories.PublishedDatasetFactory(data_catalog=daas_catalog)
    dataset_allas = factories.PublishedDatasetFactory(data_catalog=daas_catalog)
    RemoteResource.objects.create(
        dataset=dataset_lumi,
        title={"en": "LUMI resource"},
        use_category=use_category,
        data_service=service_lumi,
    )
    RemoteResource.objects.create(
        dataset=dataset_allas,
        title={"en": "Allas resource"},
        use_category=use_category,
        data_service=service_allas,
    )

    res = admin_client.get(
        "/v3/datasets?remote_resources__data_service=LUMI-AIF,Allas&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset_lumi.id), str(dataset_allas.id)}

def test_filter_by_creator_organization(admin_client, data_catalog, reference_data):
    """Test filtering datasets by creator organization. Should find creator by organization and it's parent organization."""

    parent_org = factories.OrganizationFactory(pref_label={"en": "parent_org"})
    org1 = factories.OrganizationFactory(pref_label={"en": "org1"}, parent=parent_org)
    actor = factories.DatasetActorFactory(organization=org1, roles=["creator", "publisher"])
    dataset = factories.DatasetFactory()
    dataset.actors.set([actor])
    res = admin_client.get(
        "/v3/datasets?actors__roles__creator=org1&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset.id)}

    res = admin_client.get(
        "/v3/datasets?actors__roles__creator=parent_org&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset.id)}

    org2 = factories.OrganizationFactory(pref_label={"en": "org2"}, parent=parent_org)
    actor2 = factories.DatasetActorFactory(organization=org2, roles=["creator", "publisher"])
    dataset2 = factories.DatasetFactory()
    dataset2.actors.set([actor2])

    res = admin_client.get(
        "/v3/datasets?actors__roles__creator=&pagination=false",
        content_type="application/json",
    )
    assert res.status_code == 200
    assert {d["id"] for d in res.data} == {str(dataset.id), str(dataset2.id)}


def test_filter_by_empty_values(admin_client):
    """Test that empty values in filters don't cause errors."""
    # Create params dict where all filters have an empty value
    params = dict.fromkeys(DatasetFilter.declared_filters, "")

    # Check that params contains filters that have caused problems in the past
    assert "access_rights__access_type__pref_label" in params
    assert "actors__organization__pref_label" in params
    assert "metadata_owner__organization" in params

    resp = admin_client.get("/v3/datasets", params)
    assert resp.status_code == 200


def test_filter_exclude_owned_or_shared_noop_when_value_false():
    """Guard: when value is falsy, queryset is returned unchanged."""
    # Create some datasets so that queryset is non-empty
    factories.DatasetFactory.create_batch(2)
    queryset = Dataset.objects.all()

    request = RequestFactory().get("/v3/datasets")
    dataset_filter = DatasetFilter(data={"exclude_owned_or_shared": False}, queryset=queryset, request=request)

    result = dataset_filter.filter_exclude_owned_or_shared(queryset, "exclude_owned_or_shared", False)
    assert result is queryset


def test_filter_exclude_owned_or_shared_noop_for_anonymous_user():
    """Guard: for anonymous users, filtering should be a no-op."""
    factories.DatasetFactory.create_batch(2)
    queryset = Dataset.objects.all()

    request = RequestFactory().get("/v3/datasets", {"exclude_owned_or_shared": "true"})
    request.user = AnonymousUser()
    dataset_filter = DatasetFilter(data={"exclude_owned_or_shared": True}, queryset=queryset, request=request)

    result = dataset_filter.filter_exclude_owned_or_shared(queryset, "exclude_owned_or_shared", True)
    assert set(result.values_list("id", flat=True)) == set(queryset.values_list("id", flat=True))
