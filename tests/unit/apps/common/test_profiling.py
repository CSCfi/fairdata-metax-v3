import logging
import time
from collections import Counter

from django.db import connection, utils
import pytest

from apps.common.profiling import count_queries, log_duration, log_queries
from apps.core import factories
from apps.core.models import Dataset, Provenance, Spatial

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.creates_orphans,
]


def test_count_queries():
    with count_queries() as counts:
        spatial = Spatial.objects.create(geographic_name="paikka")
        spatial.refresh_from_db()
        Provenance.objects.create(title={"en": "hello"}, spatial=spatial)
        Provenance.objects.create(title={"en": "world"})
        Provenance.objects.filter(title__en="hello").update(title={"fi": "moro"})
        Provenance.objects.all().delete()
    assert counts == {
        "total": 12,
        "SQLInsertCompiler": Counter({"total": 3, "Provenance": 2, "Spatial": 1}),
        "SQLCompiler": Counter({"total": 3, "Spatial": 1, "Provenance": 1, "Entity": 1}),
        "SQLUpdateCompiler": Counter({"total": 2, "Provenance": 2}),
        "SQLDeleteCompiler": Counter(
            {
                "total": 4,
                "Temporal": 1,
                "Provenance_is_associated_with": 1,
                "ProvenanceVariable": 1,
                "Provenance": 1,
            }
        ),
    }


def test_count_queries_log(caplog):
    logging.disable(logging.NOTSET)
    factories.DatasetFactory()
    with count_queries(log=True):
        Dataset.objects.count()
    assert len(caplog.messages) == 1
    assert "{'total': 1, 'SQLCompiler': Counter({'total': 1, 'Dataset': 1})}" in caplog.messages[0]


def test_log_duration():
    with log_duration() as times:
        time.sleep(0.01)
    assert times["duration"] >= 0.01


def test_log_queries(caplog):
    logging.disable(logging.NOTSET)
    factories.DatasetFactory(title={"en": "Hello world"})
    with log_queries():
        assert Dataset.objects.filter(title__en="Hello world").count() == 1
    assert len(caplog.messages) == 2
    messages = "\n".join(caplog.messages)
    assert "Execute SQL" in messages
    assert "Hello world" in messages
    assert "Total SQL queries" in messages


def test_log_queries_slow_limit(caplog):
    logging.disable(logging.NOTSET)
    factories.DatasetFactory(title={"en": "Hello world"})
    with log_queries(slow_limit=100, log_total=False):  # Query not logged if it takes <100 seconds
        assert Dataset.objects.filter(title__en="Hello world").count() == 1
    assert len(caplog.messages) == 0


def test_log_queries_format_query():
    l = log_queries()
    formatted = l.format_query(
        "SELECT x FROM y WHERE id IN ("
        "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    assert formatted == "SELECT x FROM y WHERE id IN (%s, %s, %s, %s, ..., %s, %s)"


def test_log_queries_format_query_values():
    l = log_queries()
    formatted = l.format_query(
        "INSERT INTO x (somefields) VALUES "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s), "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s), "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s), "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    assert formatted == (
        "INSERT INTO x (somefields) VALUES "
        "(%s, %s, %s, %s, ..., %s, %s), ..., "
        "(%s, %s, %s, %s, ..., %s, %s)"
    )


def test_log_queries_format_query_case():
    l = log_queries()
    formatted = l.format_query(
        'UPDATE "files_file" set "legacy_id"=(CASE '
        'WHEN ("files_file"."id" = %s) THEN %s '
        'WHEN ("files_file"."id" = %s) THEN %s '
        'WHEN ("files_file"."id" = %s) THEN %s '
        'WHEN ("files_file"."id" = %s) THEN %s '
        'WHEN ("files_file"."id" = %s) THEN %s ELSE NULL END)'
    )
    assert formatted == (
        'UPDATE "files_file" set "legacy_id"='
        '(CASE WHEN ("files_file"."id" = %s) THEN %s ...ELSE NULL END)'
    )


def test_log_queries_format_long_query():
    l = log_queries()
    query = "SELECT " + ", ".join(f"'hello world ({i})'" for i in range(150))
    formatted = l.format_query(query)
    assert formatted == f"{query[:1800]} ... {query[-200:]}"


def test_log_queries_query_param(admin_client, caplog):
    logging.disable(logging.NOTSET)
    dataset = factories.DatasetFactory(title={"en": "Hello world"})
    path = f"/v3/datasets/{dataset.id}?log_queries=true&slow_query_limit=10"
    res = admin_client.get(path)
    assert res.status_code == 200

    # Total query count and duration is logged at end of view
    messages = "\n".join(caplog.messages)
    assert f"{path} --- Total SQL queries:" in messages


def test_log_queries_error(caplog):
    logging.disable(logging.NOTSET)
    with pytest.raises(utils.ProgrammingError):
        with log_queries():
            with connection.cursor() as c:
                c.execute("SELECT * FROM thistabledoesnotexist")

    messages = "\n".join(caplog.messages)
    assert "ProgrammingError during query" in messages
    assert "s): SELECT * FROM thistabledoesnotexist" in messages


@pytest.mark.django_db
def test_log_queries_sensitive_data(caplog):
    logging.disable(logging.NOTSET)
    with log_queries():
        with connection.cursor() as c:
            c.execute(
                'SELECT "django_session"."session_key" FROM "django_session" '
                'WHERE "django_session"."session_key" = %s',
                ["somedjangosessionid"],
            )

    messages = "\n".join(caplog.messages)
    assert "params=******" in messages
    assert "somedjangosessionid" not in messages


@pytest.mark.django_db
def test_log_queries_analyze(caplog):
    logging.disable(logging.NOTSET)
    with log_queries(analyze=True):
        with connection.cursor() as c:
            c.execute("SELECT 1")

    messages = "\n".join(caplog.messages)
    assert "EXPLAIN ANALYZE" in messages


@pytest.mark.django_db
def test_log_queries_analyze_update(caplog):
    logging.disable(logging.NOTSET)
    with log_queries(analyze=True):
        with connection.cursor() as c:
            c.execute("UPDATE files_file SET size=1024")

    messages = "\n".join(caplog.messages)
    assert "EXPLAIN ANALYZE" not in messages  # Updates are not analyzed
