"""Base de datos: migraciones, almacén de corridas, traza guardada y endpoints del historial.

Corre contra SQLite siempre y contra Postgres si existe TEST_DATABASE_URL (la CI lo define).
"""

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient

from foco_social.api import app
from foco_social.db import DatabaseSink, RunStore, get_engine, normalize_url
from foco_social.db.migrate import upgrade
from foco_social.db.models import Base
from foco_social.monitoring import SessionCreate, SessionStore
from foco_social.runner import run_analysis
from foco_social.trace_view import summarize_trace

KEYWORDS = ["debate", "encuesta", "fraude", "voto", "inflacion", "candidato"]
BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("TEST_DATABASE_URL") else [])


@pytest.fixture(params=BACKENDS)
def db_url(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite:///{(tmp_path / 'foco.db').as_posix()}"
        upgrade(url)
        yield url
        get_engine(url).dispose()
        return
    # Postgres: un esquema descartable por test, para no pisar datos
    base = os.environ["TEST_DATABASE_URL"]
    schema = f"test_{uuid.uuid4().hex[:8]}"
    admin = sa.create_engine(normalize_url(base))
    with admin.begin() as conn:
        conn.execute(sa.text(f"CREATE SCHEMA {schema}"))
    sep = "&" if "?" in base else "?"
    url = f"{base}{sep}options=-csearch_path%3D{schema}"
    upgrade(url)
    yield url
    get_engine(url).dispose()
    with admin.begin() as conn:
        conn.execute(sa.text(f"DROP SCHEMA {schema} CASCADE"))
    admin.dispose()


@pytest.fixture
def store(db_url):
    return RunStore(get_engine(db_url))


def test_migrations_match_the_models(db_url):
    with get_engine(db_url).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_worker_claim_and_cancel_use_the_same_status_guard(store):
    store.heartbeat("present", ["kmeans"])
    store.create_run("queued-demo", "Debate", "kmeans", None, {"background": True}, queued=True)
    assert store.worker_methods() == {"kmeans"}
    assert store.claim_run("present", ["lda"]) is None
    job = store.claim_run("present", ["kmeans"])
    assert job["id"] == "queued-demo"
    store.expire_worker_runs()
    assert store.worker_owns_run(job["id"], "present")
    assert store.cancel_run(job["id"])
    assert not store.worker_owns_run(job["id"], "present")


def test_history_paginates_quick_runs_and_sessions_without_exposing_other_sessions(store):
    one, two = uuid.uuid4().hex, uuid.uuid4().hex
    store.create_run("quick-one", "Debate", "kmeans", None, {}, user_id=one)
    own = SessionStore(store.engine, one).create(SessionCreate(use_llm=False))
    other = SessionStore(store.engine, two).create(SessionCreate(use_llm=False))
    store.create_run("quick-two", "Encuestas", "lda", None, {}, user_id=two)

    filters = {"user_id": one, "user_email": "one@example.test"}
    page, total = store.list_history(**filters, mine=False, limit=2, offset=0)
    assert total == 3
    assert [(entry["kind"], entry["id"]) for entry in page] == [
        ("quick", "quick-two"),
        ("session", own.id),
    ]
    assert page[1]["theme"] == "Sesión sin iniciar"
    assert page[1]["user_email"] == "one@example.test"
    next_page, _ = store.list_history(**filters, mine=False, limit=2, offset=2)
    assert [entry["id"] for entry in next_page] == ["quick-one"]

    mine, total = store.list_history(**filters, mine=True, limit=10, offset=0)
    assert total == 2
    assert {entry["id"] for entry in mine} == {"quick-one", own.id}
    assert all(entry["id"] != other.id for entry in page + next_page)


def test_normalize_url_for_supabase_on_vercel():
    url = "postgres://u:p@host.pooler.supabase.com:6543/postgres?sslmode=require&supa=base-pooler.x"
    assert normalize_url(url) == (
        "postgresql+psycopg://u:p@host.pooler.supabase.com:6543/postgres?sslmode=require"
    )
    assert normalize_url("sqlite:///x.db") == "sqlite:///x.db"


def test_run_lifecycle_with_trace(store, settings):
    store.create_run("run-0001", "elecciones", "kmeans", None, {"depth": 2})
    assert store.get_run("run-0001")["status"] == "running"

    result = run_analysis(
        settings,
        theme="elecciones",
        keywords=KEYWORDS,
        n_topics=3,
        run_id="run-0001",
        trace_sink=DatabaseSink(store),
    )
    store.finish_run("run-0001", result, {"topics": {"ari": 0.5}})

    run = store.get_run("run-0001")
    assert run["status"] == "succeeded" and run["metrics"] == {"topics": {"ari": 0.5}}
    assert run["n_tweets"] == result.stats["n_tweets"] == len(run["assignments"])
    assert [t["path"] for t in run["topics"]] == [t.path for t in result.topics]
    first = run["assignments"][0]
    assert first["topic"] != "(sin tópico)" and first["text"]
    assert run["keyword_plan"]["source"] == "user"
    assert run["keyword_plan"]["hits"] == result.keyword_plan.hits

    # El orden entre spans que empiezan en el mismo instante no está garantizado:
    # se verifica la estructura del árbol, no la posición
    spans = store.get_spans("run-0001")
    roots = [s for s in spans if s["parent_id"] is None]
    assert [s["name"] for s in roots] == ["run"]
    ids = {s["id"] for s in spans}
    assert all(s["parent_id"] in ids for s in spans if s["parent_id"] is not None)
    assert summarize_trace(spans)["status"] == "succeeded"
    assert {s["name"] for s in spans} >= {"retrieve", "search", "split_topic[raíz]"}


def test_failed_run_keeps_its_partial_trace(store, settings):
    store.create_run("run-0002", "nada", "kmeans", None, {})
    with pytest.raises(ValueError):
        run_analysis(
            settings,
            theme="nada",
            keywords=["zzzz-no-existe"],
            run_id="run-0002",
            trace_sink=DatabaseSink(store),
        )
    store.fail_run("run-0002", "ValueError: sin mensajes")
    assert store.get_run("run-0002")["status"] == "failed"
    assert summarize_trace(store.get_spans("run-0002"))["status"] == "failed"


def test_list_runs_newest_first_with_pagination(store):
    for i in range(3):
        store.create_run(f"run-list-{i}", f"tema {i}", "lda", None, {})
    runs, total = store.list_runs(limit=2)
    assert total == 3 and [r["id"] for r in runs] == ["run-list-2", "run-list-1"]
    runs, _ = store.list_runs(limit=2, offset=2)
    assert [r["id"] for r in runs] == ["run-list-0"]


def test_deleting_a_run_removes_its_rows(store, settings):
    store.create_run("run-0003", "elecciones", "kmeans", None, {})
    result = run_analysis(
        settings, theme="elecciones", keywords=KEYWORDS, n_topics=3,
        run_id="run-0003", trace_sink=DatabaseSink(store),
    )  # fmt: skip
    store.finish_run("run-0003", result, None)
    assert store.delete_run("run-0003")
    assert store.get_run("run-0003") is None and store.get_spans("run-0003") is None
    with store.engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM spans")) == 0
        assert conn.scalar(sa.text("SELECT count(*) FROM assignments")) == 0


# --- API ------------------------------------------------------------------------


@pytest.fixture
def client(db_url, sample_csv, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("DATABASE_URL", db_url)
    return TestClient(app)


def test_api_saves_runs_and_serves_history_and_trace(client):
    assert client.get("/api/options").json()["history_available"] is True
    body = {"theme": "elecciones", "keywords": KEYWORDS, "n_topics": 3, "use_llm": False}
    resp = client.post("/api/runs", json={**body, "run_id": "web-run-0001"})
    assert resp.status_code == 200 and resp.json()["run_id"] == "web-run-0001"

    # El mismo id no se puede reusar
    assert client.post("/api/runs", json={**body, "run_id": "web-run-0001"}).status_code == 409

    history = client.get("/api/runs").json()
    assert history["total"] == 1 and history["runs"][0]["status"] == "succeeded"

    detail = client.get("/api/runs/web-run-0001").json()
    assert len([t for t in detail["topics"] if t["level"] == 1]) == 3
    assert detail["metrics"]["topics"]["ari"] is not None
    assert len(detail["assignments"]) == detail["n_tweets"]
    assert detail["keyword_plan"]["final"] == KEYWORDS
    assert set(detail["keyword_plan"]["hits"]) == set(KEYWORDS)
    assert resp.json()["keyword_plan"] == detail["keyword_plan"]

    trace = client.get("/api/runs/web-run-0001/trace").json()
    assert trace["summary"]["status"] == "succeeded"
    assert any(s["name"] == "search" for s in trace["spans"])

    assert client.get("/api/runs/no-existe").status_code == 404
    assert client.get("/api/runs/no-existe/trace").status_code == 404


def test_api_marks_failed_runs(client):
    resp = client.post(
        "/api/runs",
        json={"theme": "nada", "keywords": ["zzzz"], "use_llm": False, "run_id": "web-run-fail"},
    )
    assert resp.status_code == 404
    detail = client.get("/api/runs/web-run-fail").json()
    assert detail["status"] == "failed" and "No se encontraron" in detail["error"]


def test_unmigrated_database_does_not_block_analysis(sample_csv, monkeypatch, tmp_path):
    # La base existe pero sin tablas, como Supabase antes de `foco db upgrade`
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'vacia.db').as_posix()}")
    client = TestClient(app)
    resp = client.post(
        "/api/runs", json={"theme": "elecciones", "keywords": KEYWORDS, "use_llm": False}
    )
    assert resp.status_code == 200 and resp.json()["topics"]
    history = client.get("/api/runs")
    assert history.status_code == 503 and "foco db upgrade" in history.json()["detail"]


def test_history_requires_a_database(sample_csv, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    client = TestClient(app)
    assert client.get("/api/options").json()["history_available"] is False
    assert client.get("/api/runs").status_code == 503
