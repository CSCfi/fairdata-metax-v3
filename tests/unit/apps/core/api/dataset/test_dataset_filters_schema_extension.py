import pytest

from apps.core import factories
from apps.core.models import Dataset

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


@pytest.fixture
def schema_extension():
    return factories.SchemaExtensionFactory(
        schema_json={
            "type": "object",
            "properties": {
                "text_field": {"type": "string"},
                "int_field": {"type": "integer"},
                "bool_field": {"type": "boolean"},
                "date_field": {"type": "string", "format": "date"},
            },
            "additionalProperties": False,
        }
    )


# --- Index entries ---


def test_schema_extension_creates_index_entries(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Saving a dataset with schema_extension creates DatasetIndexEntry rows for both languages."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 42},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    dataset = Dataset.objects.get(id=resp.data["id"])
    entries = {(e.language, e.key, e.value) for e in dataset.index_entries.all()}

    text_key = f"schema_extension.{schema_extension.schema_group}.text_field"
    int_key = f"schema_extension.{schema_extension.schema_group}.int_field"

    assert ("en", text_key, "hello") in entries
    assert ("fi", text_key, "hello") in entries
    assert ("en", int_key, "42") in entries
    assert ("fi", int_key, "42") in entries


# --- Typed EAV filter ---


def test_schema_extension_typed_filter_text(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by a text schema extension field returns only matching datasets."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "world", "int_field": 2},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?schema_extension__{schema_extension.schema_group}__text_field=hello"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_typed_filter_int(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by an integer schema extension field routes to value_int."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "a", "int_field": 42},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "b", "int_field": 99},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?schema_extension__{schema_extension.schema_group}__int_field=42"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_typed_filter_bool(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by a boolean schema extension field routes to value_bool."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"bool_field": True},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"bool_field": False},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?schema_extension__{schema_extension.schema_group}__bool_field=true"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_typed_filter_date(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by a date schema extension field routes to value_date."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"date_field": "2024-01-15"},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"date_field": "2024-06-30"},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?schema_extension__{schema_extension.schema_group}__date_field=2024-01-15"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_typed_filter_or(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Comma-separated values within one param are OR'd — either value matches."""
    for text_val in ("hello", "world", "other"):
        dataset_a_json["schema_extension"] = {
            "schema_group": schema_extension.schema_group,
            "fields": {"text_field": text_val},
        }
        resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
        assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?schema_extension__{schema_extension.schema_group}__text_field=hello,world"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 2
    result_values = {r["schema_extension"]["fields"]["text_field"] for r in resp.data["results"]}
    assert result_values == {"hello", "world"}


def test_schema_extension_typed_filter_and(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """AND semantics: repeated same-field params require impossible simultaneous match;
    multiple different-field params must all be satisfied."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 2},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    # Same field repeated with different values: no dataset can satisfy both simultaneously
    param_int = f"schema_extension__{schema_extension.schema_group}__int_field"
    resp = admin_client.get(f"/v3/datasets?{param_int}=1&{param_int}=2")
    assert resp.status_code == 200
    assert resp.data["count"] == 0

    # Different fields AND'd: both conditions must be satisfied — narrows to one dataset
    param_text = f"schema_extension__{schema_extension.schema_group}__text_field"
    resp = admin_client.get(f"/v3/datasets?{param_text}=hello&{param_int}=1")
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_typed_filter_invalid_type(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Passing a non-integer value for an integer field returns 400 with a descriptive error."""
    param = f"schema_extension__{schema_extension.schema_group}__int_field"
    resp = admin_client.get(f"/v3/datasets?{param}=not-a-number")
    assert resp.status_code == 400
    assert resp.data[param] == "Invalid value 'not-a-number' for field of type 'integer'."


def test_schema_extension_typed_filter_unknown_schema_group(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by an unknown schema_group returns 400 with a descriptive error."""
    param = "schema_extension__nonexistent_group__some_field"
    resp = admin_client.get(f"/v3/datasets?{param}=value")
    assert resp.status_code == 400
    assert resp.data[param] == "No active SchemaExtension found for schema_group 'nonexistent_group'."


def test_text_field_with_comma_exact_filter(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """A text field value containing a comma can be filtered using a quoted param value.
    ?...="hello,world" must match only the dataset whose text_field is literally "hello,world".
    An unquoted ?...=hello,world is OR-split and must NOT match the comma-containing value."""
    ids = {}
    for text_val in ("hello,world", "hello", "world"):
        dataset_a_json["schema_extension"] = {
            "schema_group": schema_extension.schema_group,
            "fields": {"text_field": text_val},
        }
        resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
        assert resp.status_code == 201
        ids[text_val] = resp.data["id"]

    param = f"schema_extension__{schema_extension.schema_group}__text_field"

    # Quoted: matches only the literal "hello,world" value
    quoted_url = '/v3/datasets?' + param + '="hello,world"'
    resp = admin_client.get(quoted_url)
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == ids["hello,world"]

    # Unquoted: OR-split into "hello" and "world", must NOT match the comma-containing value
    resp = admin_client.get(f"/v3/datasets?{param}=hello,world")
    assert resp.status_code == 200
    assert resp.data["count"] == 2
    result_ids = {r["id"] for r in resp.data["results"]}
    assert result_ids == {ids["hello"], ids["world"]}


# --- Facet filter and aggregation ---


def test_schema_extension_facet_filter(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Filtering by facet_schema_extension__ filters via DatasetIndexEntry."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    matching_id = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "world", "int_field": 2},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get(
        f"/v3/datasets?facet_schema_extension__{schema_extension.schema_group}__text_field=hello"
        "&filter_language=en"
    )
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == matching_id


def test_schema_extension_aggregation(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Aggregation response includes schema extension facets under additional_metadata."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "world", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    resp = admin_client.get("/v3/datasets/aggregates?filter_language=en")
    assert resp.status_code == 200

    additional_metadata = resp.data.get("additional_metadata")
    assert additional_metadata is not None

    text_key = f"schema_extension.{schema_extension.schema_group}.text_field"
    int_key = f"schema_extension.{schema_extension.schema_group}.int_field"

    assert text_key in additional_metadata
    assert additional_metadata[text_key]["query_parameter"] == (
        f"facet_schema_extension__{schema_extension.schema_group}__text_field"
    )
    text_hits = additional_metadata[text_key]["hits"]
    assert {"value": {"en": "hello"}, "count": 1} in text_hits
    assert {"value": {"en": "world"}, "count": 1} in text_hits

    assert int_key in additional_metadata
    assert additional_metadata[int_key]["query_parameter"] == (
        f"facet_schema_extension__{schema_extension.schema_group}__int_field"
    )
    assert {"value": {"en": "1"}, "count": 2} in additional_metadata[int_key]["hits"]


def test_schema_extension_aggregation_zero_hits_fallback(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """When a facet_schema_extension__ param is active but no datasets match it after filtering,
    the aggregation still returns that value with count 0."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello"},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    facet_param = f"facet_schema_extension__{schema_extension.schema_group}__text_field"
    text_key = f"schema_extension.{schema_extension.schema_group}.text_field"

    resp = admin_client.get(
        f"/v3/datasets/aggregates?filter_language=en&{facet_param}=hello&keyword=nonexistent"
    )
    assert resp.status_code == 200

    additional_metadata = resp.data.get("additional_metadata")
    assert additional_metadata is not None
    assert text_key in additional_metadata
    assert additional_metadata[text_key]["hits"] == [{"value": {"en": "hello"}, "count": 0}]


# --- Array field filters ---


@pytest.fixture
def array_schema():
    return factories.SchemaExtensionFactory(
        schema_json={
            "type": "object",
            "properties": {
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "additionalProperties": False,
        }
    )


def test_array_field_or_filter(admin_client, dataset_a_json, data_catalog, reference_data, array_schema):
    """OR filter on an array field matches datasets containing ANY of the queried values."""
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["alpha", "beta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    id_a = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["beta", "gamma"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    id_b = resp.data["id"]

    # Dataset C has neither alpha nor gamma — should not match
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["delta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    param = f"schema_extension__{array_schema.schema_group}__tags"
    resp = admin_client.get(f"/v3/datasets?{param}=alpha,gamma")
    assert resp.status_code == 200
    assert resp.data["count"] == 2
    result_ids = {r["id"] for r in resp.data["results"]}
    assert result_ids == {id_a, id_b}


def test_array_field_and_filter(admin_client, dataset_a_json, data_catalog, reference_data, array_schema):
    """AND filter on an array field matches only datasets containing ALL of the queried values."""
    # Dataset A: has both alpha and beta — the only one that satisfies alpha AND beta
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["alpha", "beta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    id_a = resp.data["id"]

    # Dataset B: has beta but not alpha — partial match, should not appear
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["beta", "gamma"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    # Dataset C: has neither — should not appear
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["delta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    param = f"schema_extension__{array_schema.schema_group}__tags"
    resp = admin_client.get(f"/v3/datasets?{param}=alpha&{param}=beta")
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == id_a


def test_array_field_creates_index_entries_per_element(
    admin_client, dataset_a_json, data_catalog, reference_data, array_schema
):
    """An array field creates one DatasetIndexEntry per element, not one stringified entry."""
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["alpha", "beta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset = Dataset.objects.get(id=resp.data["id"])

    key = f"schema_extension.{array_schema.schema_group}.tags"
    entries = {(e.language, e.key, e.value) for e in dataset.index_entries.all()}

    assert ("en", key, "alpha") in entries
    assert ("fi", key, "alpha") in entries
    assert ("en", key, "beta") in entries
    assert ("fi", key, "beta") in entries
    assert not any("['alpha'" in e[2] for e in entries if e[1] == key)


def test_array_field_facet_filter(
    admin_client, dataset_a_json, data_catalog, reference_data, array_schema
):
    """Facet filter on an array field matches datasets whose index contains the queried value."""
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["alpha", "beta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    id_a = resp.data["id"]

    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["gamma"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    param = f"facet_schema_extension__{array_schema.schema_group}__tags"
    resp = admin_client.get(f"/v3/datasets?{param}=alpha&filter_language=en")
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == id_a


def test_array_field_aggregation(
    admin_client, dataset_a_json, data_catalog, reference_data, array_schema
):
    """Aggregation on an array field returns one bucket per element, not one stringified bucket."""
    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["alpha", "beta"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    dataset_a_json["schema_extension"] = {
        "schema_group": array_schema.schema_group,
        "fields": {"tags": ["beta", "gamma"]},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201

    facet_param = f"facet_schema_extension__{array_schema.schema_group}__tags"
    resp = admin_client.get(f"/v3/datasets/aggregates?filter_language=en&{facet_param}=alpha")
    assert resp.status_code == 200

    key = f"schema_extension.{array_schema.schema_group}.tags"
    hits = {
        h["value"]["en"]: h["count"]
        for h in resp.data["additional_metadata"][key]["hits"]
    }
    assert hits.get("alpha") == 1
    assert hits.get("beta") == 1
    assert "gamma" not in hits
    assert not any("['alpha'" in v for v in hits)
