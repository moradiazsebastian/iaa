import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foco_social import api
from foco_social.db import RunStore, get_engine
from foco_social.db import store as run_store
from foco_social.db.migrate import upgrade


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
