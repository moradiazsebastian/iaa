import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from foco_social import analysis_tools, api, monitoring, monitoring_explorer, monitoring_worker
from foco_social import worker as analysis_worker
from foco_social.db import RunStore, get_engine
from foco_social.db import store as run_store
from foco_social.db.migrate import upgrade
from foco_social.monitoring_actions import ExplorerTopic
from foco_social.monitoring_explorer import EXPLORER_CAPABILITY
from foco_social.topic_models import TopicFit


@pytest.fixture
def queue(sample_csv, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = f"sqlite:///{(tmp_path / 'queue.db').as_posix()}"
    upgrade(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("ANALYSIS_WORKER_ENABLED", "true")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    monkeypatch.setenv("OMP_NUM_THREADS", "2")
    engine = get_engine(url)
    with TestClient(api.app) as client:
        yield client, RunStore(engine)
    engine.dispose()


def body(run_id="background-example", method="kmeans"):
    return {
        "run_id": run_id,
        "theme": "Elecciones",
        "keywords": ["debate", "voto"],
        "method": method,
        "background": True,
        "use_llm": False,
        "n_topics": 3,
        "depth": 1,
    }


def test_queued_request_runs_in_a_separate_worker_process(queue):
    client, store = queue
    submission = body()
    assert client.post("/api/runs", json=submission).status_code == 503
    store.heartbeat("present", ["kmeans"])
    assert client.get("/api/options").json()["background_methods"] == ["kmeans"]
    response = client.post("/api/runs", json=submission)
    assert response.status_code == 202 and response.json()["status"] == "queued"
    assert client.post("/api/runs", json=submission).json() == response.json()
    run_id = submission["run_id"]
    assert client.get(f"/api/runs/{run_id}/trace").json()["spans"] == []
    subprocess.run([sys.executable, "-m", "foco_social.worker", "--once"], check=True, timeout=120)
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["status"] == "succeeded" and detail["background"]
    assert detail["assignments"] and detail["topics"]
    assert client.get(f"/api/runs/{run_id}/trace").json()["spans"]
    assert client.post("/api/runs", json=submission).json()["status"] == "succeeded"
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 409


def test_approved_chat_search_runs_bertopic_once_on_the_worker(queue, monkeypatch):
    client, runs = queue
    capability = monitoring.MONITORING_BERTOPIC
    runs.heartbeat("ready", ["bertopic", capability])
    calls = []
    fit = analysis_tools.fit_topics

    def group(texts, count, settings):
        calls.append(settings.topic_model)
        return fit(texts, count, settings.model_copy(update={"topic_model": "kmeans"}))

    monkeypatch.setattr(monitoring_worker, "fit_topics", group)

    def unexpected_fit(*args, **kwargs):
        pytest.fail("La API no debe volver a agrupar el corpus.")

    monkeypatch.setattr(analysis_tools, "fit_topics", unexpected_fit)
    session = client.post("/api/sessions", json={"use_llm": False}).json()
    path = f"/api/sessions/{session['id']}"
    prepared = client.post(
        f"{path}/messages",
        json={"id": str(uuid4()), "content": "Elecciones", "keywords": ["debate", "voto"]},
    ).json()
    proposal = prepared["proposal"]
    assert proposal["topic_backend"] == "bertopic_worker"
    assert analysis_worker.claim_monitoring_job(runs.engine, "first", [capability]) is None
    approval = {"proposal_id": proposal["id"], "action": "approve"}
    queued = client.post(f"{path}/decisions", json=approval).json()
    assert queued["status"] == "running" and queued["execution_step"] == "queued_grouping"
    assert "worker_job" not in queued and calls == []
    assert client.post(f"{path}/decisions", json=approval).json() == queued
    job = analysis_worker.claim_monitoring_job(runs.engine, "first", [capability])
    assert job["id"] == session["id"]
    assert analysis_worker.claim_monitoring_job(runs.engine, "second", [capability]) is None
    settings = api._settings()
    analysis_worker.execute_session_job(settings.database_url, "second", job)
    assert calls == []
    analysis_worker.execute_session_job(settings.database_url, "first", job)
    store = monitoring.SessionStore(runs.engine, None)
    stored, revision = store.load(session["id"])
    stored.worker_job.deadline = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.save(stored, revision)
    grouped = client.get(path).json()
    assert grouped["execution_step"] == "grouped" and grouped["result"] is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(
            pool.map(lambda _: client.post(f"{path}/resume-grouping").raise_for_status(), range(2))
        )
    done = client.get(path).json()
    assert done["status"] == "completed"
    assert done["result"]["topics"]
    assert calls == ["bertopic"]
    assert len(done["decisions"]) == 1
    assert client.post(f"{path}/resume-grouping").json() == done

    action = client.post(
        f"{path}/analysis-actions", json={"kind": "reclassify", "classification": "local"}
    ).json()["pending_analysis"]
    queued_again = client.post(
        f"{path}/decisions", json={"proposal_id": action["id"], "action": "approve"}
    ).json()
    assert queued_again["execution_step"] == "queued_grouping"
    job = analysis_worker.claim_monitoring_job(runs.engine, "first", [capability])
    analysis_worker.execute_session_job(settings.database_url, "first", job)
    assert client.get(path).json()["result"]["topic_version_id"] is None
    revised = client.post(f"{path}/resume-grouping").json()
    assert revised["result"]["topic_version_id"] == action["id"]
    assert revised["result"]["topic_versions"][0]["id"] == proposal["id"]
    assert revised["pending_analysis"] is None
    assert calls == ["bertopic", "bertopic"]


def test_worker_groups_a_live_corpus_without_a_twitterapi_key(queue, monkeypatch):
    client, runs = queue
    capability = monitoring.MONITORING_BERTOPIC
    runs.heartbeat("ready", [capability])
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "test-api-only")
    session = client.post("/api/sessions", json={"use_llm": False, "source": "twitterapi"}).json()
    path = f"/api/sessions/{session['id']}"
    proposal = client.post(
        f"{path}/messages",
        json={"id": str(uuid4()), "content": "Debate", "keywords": ["debate"]},
    ).json()["proposal"]
    assert proposal["topic_backend"] == "bertopic_worker"
    downloads = []
    fitted = []

    def download(_, url, **kwargs):
        downloads.append(url)
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "tweets": [
                    {
                        "id": str(i),
                        "createdAt": proposal["scope"]["since"],
                        "text": f"Debate sobre {'trenes' if i < 8 else 'escuelas'} número {i}",
                    }
                    for i in range(16)
                ],
                "has_next_page": False,
                "next_cursor": "",
            },
        )

    def group(texts, count, settings):
        assert settings.twitterapi_io_api_key is None
        assert settings.llm_provider == "none"
        assert settings.topic_model == "bertopic"
        fitted.append(texts)
        return TopicFit(labels=np.repeat([0, 1], 8), confidence=np.ones(16))

    monkeypatch.setattr(httpx.Client, "get", download)
    monkeypatch.setattr(monitoring_worker, "fit_topics", group)
    assert downloads == []
    assert client.post(f"{path}/resume-grouping").json()["status"] == "awaiting_approval"
    approved = client.post(
        f"{path}/decisions", json={"proposal_id": proposal["id"], "action": "approve"}
    ).json()
    assert approved["execution_step"] == "queued_grouping" and len(downloads) == 1
    monkeypatch.delenv("TWITTERAPI_IO_API_KEY")
    job = analysis_worker.claim_monitoring_job(runs.engine, "worker", [capability])
    analysis_worker.execute_session_job(api._settings().database_url, "worker", job)
    assert len(fitted) == 1 and len(fitted[0]) == 16
    assert client.get(path).json()["execution_step"] == "grouped"
    done = client.post(f"{path}/resume-grouping").json()
    assert done["status"] == "completed" and len(downloads) == 1
    assert len(done["result"]["topics"]) == 2
    assert done["result"]["live_coverage"]["requests"] == 1
    assert len(done["result"]["tweet_reviews"]) == 16
    names = [span["name"] for span in done["result"]["trace_spans"]]
    assert names.count("fit.bertopic") == 1 and names.count("review_tweets") == 1


def test_chat_explorer_requires_approval_and_keeps_the_original_round(queue, monkeypatch):
    client, runs = queue
    session = client.post("/api/sessions", json={"use_llm": False}).json()
    path = f"/api/sessions/{session['id']}"
    plan = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate", "voto"]}
    ).json()["proposal"]
    run = client.post(
        f"{path}/decisions", json={"proposal_id": plan["id"], "action": "approve"}
    ).json()
    assert run["status"] == "completed"
    requests = []

    def explore(texts):
        requests.append(texts)
        assert len(texts) == 20
        return [
            ExplorerTopic(
                topic_id=0,
                count=20,
                pct=100,
                keywords=["debate"],
                representative_docs=texts[:1],
            )
        ]

    monkeypatch.setattr(monitoring_worker, "explore_topics", explore)
    body = {"kind": "explore_topics", "round_number": 1, "sample_size": 20}
    assert client.post(f"{path}/analysis-actions", json=body).status_code == 409
    runs.heartbeat("explorer", [EXPLORER_CAPABILITY])
    proposed = client.post(f"{path}/analysis-actions", json=body).json()
    assert proposed["status"] == "awaiting_approval"
    action = proposed["pending_analysis"]
    assert action["messages"] == 20 and action["scope"]["round_number"] == 1
    assert not analysis_worker.claim_monitoring_job(runs.engine, "worker", [EXPLORER_CAPABILITY])
    assert not requests
    approval = {"proposal_id": action["id"], "action": "approve"}
    queued = client.post(f"{path}/decisions", json=approval).json()
    assert queued["execution_step"] == "queued_explorer"
    assert client.post(f"{path}/decisions", json=approval).json() == queued
    assert not analysis_worker.claim_monitoring_job(
        runs.engine, "basic", [monitoring.MONITORING_BERTOPIC]
    )
    job = analysis_worker.claim_monitoring_job(runs.engine, "worker", [EXPLORER_CAPABILITY])
    analysis_worker.execute_session_job(api._settings().database_url, "worker", job)
    done = client.post(f"{path}/resume-grouping").json()
    assert done["status"] == "completed" and done["result"] == run["result"]
    assert done["analysis_executions"][-1]["explorer_topics"][0]["name"] == "Tópico exploratorio 1"
    assert client.post(f"{path}/resume-grouping").json() == done
    assert len(requests) == 1


def test_explorer_adapter_invokes_the_original_entrypoint_with_only_the_sample(
    tmp_path, monkeypatch
):
    import csv
    import json

    script = tmp_path / "topic_modeling.py"
    script.touch()
    monkeypatch.setattr(monitoring_explorer, "EXPLORER_SCRIPT", script)

    def load(path):
        assert path == str(script)

        def run(args):
            assert args.sample is None and args.slow is False
            with Path(args.input).open(encoding="utf-8", newline="") as stream:
                assert list(csv.DictReader(stream)) == [
                    {"id": "0", "text": 'Debate, "tren"'},
                    {"id": "1", "text": "Escuelas\nprimarias"},
                ]
            (Path(args.out_dir) / "topics_summary.json").write_text(
                json.dumps(
                    [
                        {
                            "topic_id": -1,
                            "count": 2,
                            "pct": 100,
                            "keywords": [],
                            "representative_docs": [],
                        }
                    ]
                ),
                encoding="utf-8",
            )

        return {"cmd_run": run}

    monkeypatch.setattr(monitoring_explorer.runpy, "run_path", load)
    assert (
        monitoring_explorer.explore_topics(['Debate, "tren"', "Escuelas\nprimarias"])[0].count == 2
    )


def test_chat_orchestrator_prepares_explorer_in_natural_language(queue, monkeypatch):
    client, runs = queue
    created = client.post("/api/sessions", json={"use_llm": False}).json()
    path = f"/api/sessions/{created['id']}"
    plan = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate", "voto"]}
    ).json()["proposal"]
    client.post(
        f"{path}/decisions", json={"proposal_id": plan["id"], "action": "approve"}
    ).raise_for_status()
    store = monitoring.SessionStore(runs.engine, None)
    state, revision = store.load(created["id"])
    state.use_llm = True
    store.save(state, revision)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    runs.heartbeat("explorer", [EXPLORER_CAPABILITY])

    def intent(self, state, proposal, request):
        fields = {"reply": "", "since": None, "until": None, "keywords": None, "live_clauses": None}
        if request.content == "Dale":
            return monitoring.FollowupIntent(
                action="approve", confirmation="unconditional", **fields
            )
        return monitoring.FollowupIntent(
            action="explore_topics", explorer_round=1, explorer_sample=25, **fields
        )

    monkeypatch.setattr(monitoring.MonitoringService, "_followup_intent", intent)
    proposed = client.post(
        f"{path}/turns",
        json={
            "id": str(uuid4()),
            "proposal_id": plan["id"],
            "content": "¿Hay temas que no vimos en la primera ronda? Explorá 25 mensajes.",
        },
    ).json()
    action = proposed["pending_analysis"]
    assert proposed["status"] == "awaiting_approval" and action["messages"] == 25
    assert action["max_llm_calls"] == 1
    assert not analysis_worker.claim_monitoring_job(runs.engine, "worker", [EXPLORER_CAPABILITY])
    approved = client.post(
        f"{path}/turns",
        json={
            "id": str(uuid4()),
            "proposal_id": action["id"],
            "content": "Dale",
        },
    ).json()
    assert approved["execution_step"] == "queued_explorer"

    class Labeler:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert task == "label_topics" and "en español" in system
            assert "Train timetables" in user
            return schema.model_validate(
                {
                    "topics": [
                        {
                            "cluster_id": 0,
                            "name": "Horarios de trenes",
                            "description": "Cambios de horario.",
                        }
                    ]
                }
            )

    monkeypatch.setattr(monitoring, "LLM", Labeler)
    monkeypatch.setattr(
        monitoring_worker,
        "explore_topics",
        lambda texts: [
            ExplorerTopic(
                topic_id=0,
                count=len(texts),
                pct=100,
                keywords=["trains"],
                representative_docs=["Train timetables"],
            )
        ],
    )
    job = analysis_worker.claim_monitoring_job(runs.engine, "worker", [EXPLORER_CAPABILITY])
    analysis_worker.execute_session_job(api._settings().database_url, "worker", job)
    result = client.post(f"{path}/resume-grouping").json()
    assert result["analysis_executions"][-1]["explorer_topics"][0]["name"] == "Horarios de trenes"


@pytest.mark.parametrize("installed, method", [(True, "bertopic"), (False, "kmeans")])
def test_chat_uses_bertopic_locally_and_kmeans_if_unavailable(
    queue, monkeypatch, installed, method
):
    client, _ = queue
    monkeypatch.setattr(monitoring, "find_spec", lambda _: installed)
    session = client.post("/api/sessions", json={"use_llm": False}).json()
    prepared = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"id": str(uuid4()), "content": "Elecciones", "keywords": ["debate", "voto"]},
    ).json()
    assert prepared["proposal"]["topic_backend"] == method


def test_stale_queued_chat_search_is_failed_without_reclaiming(queue):
    client, runs = queue
    capability = monitoring.MONITORING_BERTOPIC
    runs.heartbeat("ready", [capability])
    session = client.post("/api/sessions", json={"use_llm": False}).json()
    path = f"/api/sessions/{session['id']}"
    prepared = client.post(
        f"{path}/messages",
        json={"id": str(uuid4()), "content": "Elecciones", "keywords": ["debate"]},
    ).json()
    client.post(
        f"{path}/decisions", json={"proposal_id": prepared["proposal"]["id"], "action": "approve"}
    ).raise_for_status()
    store = monitoring.SessionStore(runs.engine, None)
    state, revision = store.load(session["id"])
    state.worker_job.deadline = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.save(state, revision)
    failed = client.get(path).json()
    assert failed["status"] == "failed" and "Venció" in failed["error"]
    assert failed["result"] is None and failed["execution_step"] is None
    assert analysis_worker.claim_monitoring_job(runs.engine, "first", [capability]) is None


def test_background_can_be_cancelled_with_one_claim_and_cannot_be_reopened(queue):
    client, store = queue
    store.heartbeat("first", ["kmeans"])
    store.heartbeat("second", ["kmeans", "bertopic"])
    assert "bertopic" in client.get("/api/options").json()["methods"]
    bertopic = body("queued-bertopic", "bertopic")
    bertopic.pop("background")
    assert client.post("/api/runs", json=bertopic).status_code == 202
    assert client.post("/api/runs/queued-bertopic/cancel").json()["status"] == "cancelled"
    submission = body()
    assert client.post("/api/runs", json=submission).status_code == 202
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(
            pool.map(lambda worker: store.claim_run(worker, ["kmeans"]), ["first", "second"])
        )
    assert sum(job is not None for job in claimed) == 1
    path = f"/api/runs/{submission['run_id']}"
    assert client.delete(path).status_code == 409
    assert client.post(f"{path}/cancel").json()["status"] == "cancelled"
    assert client.post(f"{path}/cancel").json()["status"] == "cancelled"
    for worker in ("first", "second"):
        assert not store.worker_owns_run(submission["run_id"], worker)
        store.fail_run(submission["run_id"], "resultado tardío", worker_id=worker)
    assert client.get(path).json()["status"] == "cancelled"
    assert store.claim_run("first", ["kmeans", "bertopic"]) is None


def test_worker_expiry_only_fails_the_claimed_run(queue, monkeypatch):
    client, store = queue
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(run_store, "_now", lambda: now)
    store.heartbeat("worker", ["kmeans"])
    assert client.post("/api/runs", json=body()).status_code == 202
    assert store.claim_run("worker", ["kmeans"]) is not None
    store.create_run("inline-run", "Elecciones", "kmeans", None, {})
    now += timedelta(minutes=1)
    assert client.get("/api/runs/background-example").json()["status"] == "failed"
    assert client.get("/api/runs/inline-run").json()["status"] == "running"
    assert client.get("/api/options").json()["background_methods"] == []
