import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foco_social import api, monitoring
from foco_social.auth import User, current_user
from foco_social.db import get_engine
from foco_social.db.migrate import upgrade


@pytest.fixture
def client(sample_csv, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = f"sqlite:///{(tmp_path / 'monitoring.db').as_posix()}"
    upgrade(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    with TestClient(api.app) as client:
        yield client
    get_engine(url).dispose()


def pilot(client, *, keywords=None):
    state = client.post("/api/sessions", json={"use_llm": False}).json()
    response = client.post(
        f"/api/sessions/{state['id']}/messages",
        json={"content": "Elecciones presidenciales", "keywords": keywords or ["debate", "voto"]},
    )
    response.raise_for_status()
    return response.json()


def test_chat_stream_persists_only_the_completed_reply(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-stream")
    calls = []

    class Narrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            return schema(
                action="reply",
                reply="Encontré una reacción.",
                since=None,
                until=None,
                keywords=None,
                live_clauses=None,
            )

        def stream_text(self, system, answer, emit, *, task):
            calls.append(answer)
            emit("Encontré ")
            emit("una reacción.")
            return answer

    monkeypatch.setattr(monitoring, "LLM", Narrator)
    session = client.post("/api/sessions", json={"use_llm": True}).json()
    path = f"/api/sessions/{session['id']}"
    plan = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate"]}
    ).json()
    body = {
        "id": str(uuid4()),
        "proposal_id": plan["proposal"]["id"],
        "content": "¿Qué encontraste?",
    }
    headers = {"Accept": "text/event-stream"}
    response = client.post(f"{path}/turns", headers=headers, json=body)
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.count("event: text_delta") == 2
    assert (
        response.text.index("Encontré ")
        < response.text.index("una reacción.")
        < response.text.index("event: final")
    )
    saved = client.get(path).json()
    assert saved["turns"][-1]["reply"] == "Encontré una reacción."
    assert saved["status"] == "awaiting_approval" and saved["decisions"] == []
    assert "text_delta" not in client.post(f"{path}/turns", headers=headers, json=body).text
    assert calls == ["Encontré una reacción."]


def test_stream_yields_text_before_operation_finishes():
    import asyncio

    from pydantic import BaseModel

    from foco_social.monitoring_stream import stream_session, text_emitter

    done = Event()

    class Result(BaseModel):
        id: str = "persisted"

    def operation():
        text_emitter()("Primer fragmento")
        assert done.wait(5)
        return Result()

    async def read():
        iterator = stream_session(operation).body_iterator
        assert (await anext(iterator)).startswith(":")
        assert "Primer fragmento" in await asyncio.wait_for(anext(iterator), 3)
        done.set()
        assert "event: final" in await asyncio.wait_for(anext(iterator), 3)
        await iterator.aclose()

    asyncio.run(read())


def test_initial_plan_explanation_uses_saved_scope_without_narration(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-stream")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-twitter")
    monkeypatch.setenv("MONITORING_X_EXPLORATION", "false")

    class Planner:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            return schema(
                theme="Aniversario de ChatGPT",
                keywords=["ChatGPT"],
                since="2026-11-30T03:00:00Z",
                until="2026-12-01T03:00:00Z",
                reason="Buscar reacciones.",
                search_kind="event",
                window_hours=None,
                period_reason="Día del aniversario.",
            )

    monkeypatch.setattr(monitoring, "LLM", Planner)
    state = client.post("/api/sessions", json={"source": "twitterapi", "max_cost_usd": 0.02}).json()
    path = f"/api/sessions/{state['id']}"
    response = client.post(
        f"{path}/messages",
        json={
            "content": "¿Qué se menciona en torno al cuarto aniversario de ChatGPT?",
            "time_zone": "America/Buenos_Aires",
        },
        headers={"Accept": "text/event-stream"},
    )
    saved = client.get(path).json()
    explanation = saved["initial_plan_explanation"]
    assert "X (Twitter)" in explanation
    assert "desde el 30/11/2026 a las 00:00 hasta el 01/12/2026 a las 00:00" in explanation
    assert "aprobarlo para iniciar" in explanation
    assert response.text.count("event: text_delta") == 1
    assert explanation in response.text
    assert saved["status"] == "awaiting_approval" and saved["decisions"] == []
    assert saved["result"] is None


def test_opening_conversation_persists_replies_and_proposes_only_when_ready(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake")
    calls = []
    outcomes = iter(
        [
            {
                "action": "reply",
                "reply": "Puedo analizar conversaciones en X.",
                "plan": None,
                "brief": None,
            },
            {"action": "clarify", "reply": "¿Qué anuncio?", "plan": None, "brief": None},
            {
                "action": "propose",
                "reply": None,
                "brief": "Analizar el anuncio de trenes.",
                "plan": {
                    "theme": "Anuncio de trenes",
                    "keywords": ["trenes"],
                    "reason": "Revisar reacciones.",
                    "since": None,
                    "until": None,
                    "search_kind": "event",
                    "window_hours": 4,
                    "period_reason": "Últimas cuatro horas.",
                },
            },
        ]
    )

    class Planner:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert schema is monitoring.OpeningIntent
            calls.append(json.loads(user))
            return schema.model_validate(next(outcomes))

    def no_download(*args, **kwargs):
        pytest.fail("Este intercambio no debe descargar mensajes.")

    monkeypatch.setattr(monitoring, "LLM", Planner)
    monkeypatch.setattr(monitoring, "explore_x", no_download)
    monkeypatch.setattr(monitoring, "exploration_clause", lambda content: None)
    created = client.post("/api/sessions", json={"source": "twitterapi"}).json()
    path = f"/api/sessions/{created['id']}"

    opening = {"id": str(uuid4()), "content": "Hola, ¿qué hacés?"}
    first = client.post(f"{path}/messages", json=opening).json()
    assert first["status"] == "draft" and first["proposal"] is None
    assert first["opening_turns"][0]["reply"] == "Puedo analizar conversaciones en X."
    assert client.get(path).json()["opening_turns"] == first["opening_turns"]
    assert client.post(f"{path}/messages", json=opening).json() == first
    conflict = client.post(f"{path}/messages", json={**opening, "content": "Otro tema"})
    assert conflict.status_code == 409

    second = client.post(
        f"{path}/messages", json={"id": str(uuid4()), "content": "El anuncio"}
    ).json()
    assert second["status"] == "draft" and second["opening_turns"][-1]["reply"] == "¿Qué anuncio?"
    final = client.post(
        f"{path}/messages", json={"id": str(uuid4()), "content": "El de trenes"}
    ).json()
    assert len(calls) == 3
    assert calls[-1]["prior_turns"][-1] == {"user": "El anuncio", "assistant": "¿Qué anuncio?"}
    assert final["status"] == "awaiting_approval"
    assert final["decisions"] == [] and final["result"] is None
    assert final["monitoring_brief"] == "Analizar el anuncio de trenes."
    assert final["opening_turns"][-1]["request"]["content"] == "El de trenes"
    assert final["proposal"]["scope"]["keywords"] == ["trenes"]


@pytest.mark.parametrize("budget", [None, 0.02])
def test_the_plan_counts_optional_streamed_review_before_approval(client, monkeypatch, budget):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-stream")

    class Narrator:
        def __init__(self, settings):
            pass

        def stream_text(self, system, answer, emit, *, task):
            emit(answer)
            return answer

    monkeypatch.setattr(monitoring, "LLM", Narrator)
    message = {"content": "Debate", "keywords": ["debate"]}

    def prepare(headers=None):
        initial = client.post("/api/sessions", json={"max_cost_usd": budget}).json()
        path = f"/api/sessions/{initial['id']}"
        response = client.post(f"{path}/messages", json=message, headers=headers)
        assert response.is_success
        return client.get(path).json()

    baseline = prepare()
    streamed = prepare({"Accept": "text/event-stream"})
    extra = int(budget is None)
    assert streamed["proposal"]["max_llm_calls"] == baseline["proposal"]["max_llm_calls"] + extra
    assert bool(streamed["initial_narration"]) == bool(extra)
    assert streamed["status"] == "awaiting_approval" and streamed["decisions"] == []


def decide(client, state, action, **fields):
    return client.post(
        f"/api/sessions/{state['id']}/decisions",
        json={"proposal_id": state["proposal"]["id"], "action": action, **fields},
    )


@pytest.mark.parametrize(
    ("http_status", "budget", "expected_requests"),
    [(200, None, 1), (503, None, 1), (200, 0.001, 0)],
)
def test_initial_x_exploration_is_bounded_and_never_executes_plan(
    client, monkeypatch, http_status, budget, expected_requests
):
    import httpx

    from foco_social.sources import twitterapi

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setattr(twitterapi._pacer, "wait", lambda *args: True)
    calls = []

    def download(_, url, *, params, timeout):
        calls.append(params)
        assert "(Banco Central)" in params["query"] and timeout <= 4
        assert "cursor" not in params
        published_at = int(params["query"].split("until_time:")[1]) - 60
        return httpx.Response(
            http_status,
            request=httpx.Request("GET", url),
            json={
                "tweets": [
                    {
                        "id": str(i),
                        "text": "#TasaNueva",
                        "createdAt": datetime.fromtimestamp(published_at, timezone.utc).isoformat(),
                    }
                    for i in (1, 2)
                ],
                "has_next_page": True,
                "next_cursor": "not-used",
            },
        )

    class Planner:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert ("#tasanueva" in system) == (http_status == 200 and expected_requests == 1)
            return schema(
                theme="Banco Central",
                keywords=["Banco Central"],
                reason="Contexto",
                since=None,
                until=None,
                search_kind="event",
                window_hours=8,
                period_reason="Evento reciente",
            )

    monkeypatch.setattr(httpx.Client, "get", download)
    monkeypatch.setattr(monitoring, "LLM", Planner)
    monkeypatch.setattr(
        monitoring, "run_analysis", lambda *a, **kw: pytest.fail("descarga sin aprobación")
    )
    state = client.post(
        "/api/sessions", json={"source": "twitterapi", "max_cost_usd": budget}
    ).json()
    path = f"/api/sessions/{state['id']}"
    payload = {"content": "¿Qué anunció el Banco Central hoy?"}
    state = client.post(f"{path}/messages", json=payload).json()
    assert state["status"] == "awaiting_approval" and state["result"] is None
    assert state["summary"]["rounds"] == []
    if expected_requests:
        assert state["initial_exploration"]["coverage"]["requests"] == 1
    else:
        assert state["initial_exploration"] is None
    assert client.post(f"{path}/messages", json=payload).status_code == 409
    assert len(calls) == expected_requests
    assert state["summary"]["exploration_cost_usd"] == (
        0.0003 if http_status == 200 and expected_requests else 0
    )


def test_edit_requires_new_approval_and_result_survives_reconnection(client):
    state = pilot(client)
    assert state["status"] == "awaiting_approval" and state["result"] is None
    get_engine(api._settings().database_url).dispose()
    with TestClient(api.app) as reconnected:
        assert reconnected.get(f"/api/sessions/{state['id']}").json() == state
        scope = {**state["proposal"]["scope"], "max_tweets": 24}
        edited = decide(reconnected, state, "edit", scope=scope).json()
        assert edited["proposal"]["id"] != state["proposal"]["id"]
        assert edited["status"] == "awaiting_approval" and edited["result"] is None
        assert decide(reconnected, state, "approve").status_code == 409
        completed = decide(reconnected, edited, "approve").json()
    assert completed["status"] == "completed"
    result = completed["result"]
    assert len(result["assignments"]) == 24 and result["topics"]
    assert decide(client, edited, "approve").json() == completed
    assert client.get(f"/api/sessions/{state['id']}").json() == completed


def test_rejection_and_unapproved_plan_never_search(client, monkeypatch):
    calls = []
    monkeypatch.setattr(monitoring, "run_analysis", lambda *a, **k: calls.append(True))
    state = pilot(client)
    assert decide(client, state, "reject").json()["status"] == "rejected"
    assert decide(client, state, "approve").status_code == 409
    assert calls == []


@pytest.mark.parametrize(
    "keywords, status", [(["debate", "voto"], "succeeded"), (["inexistente1234"], "no_matches")]
)
def test_results_preserve_execution_steps_after_reload(client, keywords, status):
    state = pilot(client, keywords=keywords)
    completed = decide(client, state, "approve").json()
    result = completed["result"]
    assert result["trace"]["status"] == status
    spans = result["trace_spans"]
    assert result["trace"]["spans"] == len(spans)
    assert {"run", "retrieve", "search"} <= {span["name"] for span in spans}
    if status == "succeeded":
        assert {"review_tweets", "fit.kmeans"} <= {span["name"] for span in spans}
    assert all(span["run_id"] == state["proposal"]["id"] for span in spans)
    assert all(not span["input"] and not span["output"] and not span["error"] for span in spans)
    assert client.get(f"/api/sessions/{state['id']}").json()["result"]["trace_spans"] == spans


def test_concurrent_approval_does_not_execute_the_same_proposal_twice(client, monkeypatch):
    state = pilot(client)
    entered, release = Event(), Event()
    real_run = monitoring.run_analysis
    calls = []

    def wait_before_running(*args, **kwargs):
        calls.append(True)
        entered.set()
        assert release.wait(10)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(monitoring, "run_analysis", wait_before_running)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(decide, client, state, "approve")
        try:
            assert entered.wait(10)
            duplicate = decide(client, state, "approve")
            assert duplicate.status_code == 200
            assert duplicate.json()["status"] == "running"
        finally:
            release.set()
        assert first.result(timeout=15).json()["status"] == "completed"
    assert calls == [True]


def test_session_is_private_to_its_owner(client, monkeypatch):
    owner = User(uuid4().hex, "one@example.test")
    other = User(uuid4().hex, "two@example.test")
    monkeypatch.setitem(api.app.dependency_overrides, current_user, lambda: owner)
    state = pilot(client)
    monkeypatch.setitem(api.app.dependency_overrides, current_user, lambda: other)
    assert client.get(f"/api/sessions/{state['id']}").status_code == 404
    assert decide(client, state, "approve").status_code == 404


def test_history_uses_session_proposal_and_result(client):
    state = pilot(client)
    completed = decide(client, state, "approve").json()
    page = client.get("/api/history").json()
    assert page["total"] == 1
    entry = page["entries"][0]
    assert (entry["id"], entry["kind"], entry["theme"], entry["status"]) == (
        state["id"],
        "session",
        state["proposal"]["scope"]["theme"],
        "completed",
    )
    assert entry["n_tweets"] == completed["result"]["stats"]["n_tweets"]


def test_history_migration_preserves_sessions_created_at_revision_0005(tmp_path):
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    upgrade(url, "0005")
    engine = get_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO monitoring_sessions (id, revision, state) VALUES (:id, 0, :state)"),
            {
                "id": "legacy",
                "state": '{"created_at":"2026-11-29T12:00:00.123456Z","status":"draft"}',
            },
        )
    upgrade(url)
    with engine.connect() as connection:
        date = connection.execute(
            text("SELECT created_at FROM monitoring_sessions WHERE id = 'legacy'")
        ).scalar_one()
        assert date == "2026-11-29 12:00:00.123456"
    engine.dispose()


def test_approved_pilot_can_return_no_matches(client):
    state = pilot(client, keywords=["palabra-inexistente-1234"])
    state = decide(client, state, "approve").json()
    assert state["status"] == "completed"
    assert state["result"]["stats"]["status"] == "no_matches"
    assert state["result"]["assignments"] == []


@pytest.mark.parametrize(
    "key, expected", [(None, "dataset"), ("", "dataset"), ("test", "twitterapi")]
)
def test_chat_session_resolves_automatic_source_on_the_server(client, monkeypatch, key, expected):
    if key is None:
        monkeypatch.delenv("TWITTERAPI_IO_API_KEY", raising=False)
    else:
        monkeypatch.setenv("TWITTERAPI_IO_API_KEY", key)
    response = client.post("/api/sessions", json={"source": "auto"})
    assert response.status_code == 201
    state = response.json()
    assert state["source"] == expected and state["use_llm"] is True
    assert client.get(f"/api/sessions/{state['id']}").json()["source"] == expected


def test_live_search_requires_key_and_approval_and_never_redownloads(client, monkeypatch):
    import httpx

    monkeypatch.delenv("TWITTERAPI_IO_API_KEY", raising=False)
    session = client.post("/api/sessions", json={"use_llm": False, "source": "twitterapi"}).json()
    path = f"/api/sessions/{session['id']}/messages"
    message = {"content": "Debate presidencial", "keywords": ["debate"]}
    assert client.get("/api/options").json()["live_search_available"] is False
    assert client.post(path, json=message).status_code == 409

    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    requests = []

    def download(_, url, *, params, timeout):
        requests.append(params)
        assert url == "https://api.twitterapi.io/twitter/tweet/advanced_search"
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"tweets": [], "has_next_page": False, "next_cursor": ""},
        )

    monkeypatch.setattr(httpx.Client, "get", download)
    state = client.post(path, json=message).json()
    assert state["status"] == "awaiting_approval" and requests == []
    live = state["proposal"]["live_search"]
    assert state["proposal"]["scope"]["max_tweets"] == 80
    assert live["max_requests"] == 5
    assert live["queries"][0]["query"].startswith('("debate") since_time:')
    completed = decide(client, state, "approve").json()
    assert completed["status"] == "completed"
    assert completed["result"]["stats"]["status"] == "no_matches"
    assert completed["result"]["live_coverage"]["partial"] is False
    assert requests == [{"query": live["queries"][0]["query"], "queryType": "Latest"}]
    assert decide(client, state, "approve").json() == completed
    assert len(requests) == 1
    next_path = f"/api/sessions/{session['id']}/next-search"
    followup = client.post(next_path).json()
    assert followup["status"] == "awaiting_approval"
    assert followup["proposal"]["id"] != state["proposal"]["id"]
    assert followup["previous_pilots"][0]["result"] == completed["result"]
    assert client.post(next_path).status_code == 409
    assert len(requests) == 1
    assert decide(client, followup, "approve").json()["status"] == "completed"
    assert len(requests) == 2


def test_conversation_revises_before_approval_and_restores_turns(client, monkeypatch):
    import json

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    initial = client.post("/api/sessions", json={"source": "twitterapi"}).json()
    path = f"/api/sessions/{initial['id']}"
    state = client.post(
        f"{path}/messages",
        json={
            "content": "Analizá la reacción al programa",
            "keywords": ["debate"],
        },
    ).json()
    old_id = state["proposal"]["id"]
    deadline = state["proposal"]["scope"]["until"]
    calls = []
    operations = []

    class Planner:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            payload = json.loads(user)
            calls.append(payload)
            if "desde" in payload["message"]:
                return schema(
                    action="revise",
                    reply="Ajusté el comienzo de la búsqueda.",
                    since="2026-01-30T01:00:00+00:00",
                    until="2026-01-30T03:00:00+00:00",
                    keywords=None,
                    live_clauses=None,
                )
            assert payload["context"]["result"]["stats"]["n_tweets"] == 4
            return schema(
                action="reply",
                reply="El piloto recuperó cuatro mensajes.",
                since=None,
                until=None,
                keywords=None,
                live_clauses=None,
            )

    def execute(_, session, proposal):
        operations.append(proposal.id)
        return monitoring.PilotResult(
            topics=[],
            assignments=[],
            stats={"status": "succeeded", "n_tweets": 4},
            trace={},
        )

    monkeypatch.setattr(monitoring, "LLM", Planner)
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", execute)

    def send(content, proposal_id, request_id=None):
        return {
            "id": request_id or str(uuid4()),
            "proposal_id": proposal_id,
            "content": content,
            "time_zone": "America/Argentina/Buenos_Aires",
        }

    edit_request = send("Aprobá, pero buscá desde las 22", old_id)
    revised = client.post(f"{path}/turns", json=edit_request).json()
    assert revised["status"] == "awaiting_approval" and operations == []
    assert calls[0]["context"]["scope"]["until"] == deadline
    assert revised["proposal"]["scope"]["since"] == "2026-01-30T01:00:00Z"
    assert revised["superseded_plans"][0]["id"] == old_id
    assert decide(client, state, "approve").status_code == 409
    assert client.post(f"{path}/turns", json=send("Aprobá este plan", old_id)).status_code == 409
    current_id = revised["proposal"]["id"]
    approval = send("Aprobá este plan.", current_id)
    completed = client.post(f"{path}/turns", json=approval).json()
    assert completed["status"] == "completed" and operations == [current_id]
    assert client.post(f"{path}/turns", json=approval).json() == completed
    assert decide(client, revised, "approve").json() == completed
    answered = client.post(
        f"{path}/turns", json=send("¿Cuántos mensajes encontró el piloto?", current_id)
    ).json()
    assert answered["turns"][-1]["reply"] == "El piloto recuperó cuatro mensajes."
    assert answered["turns"][-1]["before_decision"] is False
    assert len(calls) == 2 and operations == [current_id]
    assert client.get(path).json() == answered


def test_conversation_accepts_aprobar_el_plan_as_explicit_approval(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    state = client.post("/api/sessions", json={}).json()
    path = f"/api/sessions/{state['id']}"
    state = client.post(
        f"{path}/messages", json={"content": "Debate presidencial", "keywords": ["debate"]}
    ).json()
    proposal_id = state["proposal"]["id"]
    monkeypatch.setattr(
        monitoring.MonitoringService,
        "_followup_intent",
        lambda *args: pytest.fail("La aprobación explícita no requiere un modelo"),
    )
    monkeypatch.setattr(
        monitoring.MonitoringService,
        "_execute",
        lambda *args: monitoring.PilotResult(
            topics=[], assignments=[], stats={"status": "succeeded"}, trace={}
        ),
    )
    response = client.post(
        f"{path}/turns",
        json={"id": str(uuid4()), "proposal_id": proposal_id, "content": "aprobar el plan"},
    )
    assert response.status_code == 200
    completed = response.json()
    assert completed["status"] == "completed"
    assert completed["decisions"][-1]["decision"]["proposal_id"] == proposal_id
    assert completed["decisions"][-1]["decision"]["action"] == "approve"


@pytest.mark.parametrize(
    ("message", "action", "confirmation", "max_tweets", "expected"),
    [
        ("aprobado", "approve", "unconditional", None, "completed"),
        ("ejecuta el plan", "approve", "unconditional", None, "completed"),
        ("ok, prosigamos", "approve", "unconditional", None, "completed"),
        ("¿Aprobar el plan?", "reply", None, None, "awaiting_approval"),
        ("sí", "approve", "ambiguous", None, "awaiting_approval"),
        ("ejecutalo solo si es gratis", "approve", "conditional", None, "awaiting_approval"),
        ("aprobado, pero con 60 mensajes", "approve", "unconditional", 60, "awaiting_approval"),
    ],
)
def test_conversation_executes_only_unconditional_semantic_authorization(
    client, monkeypatch, message, action, confirmation, max_tweets, expected
):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    state = client.post("/api/sessions", json={}).json()
    path = f"/api/sessions/{state['id']}"
    state = client.post(
        f"{path}/messages", json={"content": "Debate presidencial", "keywords": ["debate"]}
    ).json()
    proposal_id = state["proposal"]["id"]

    def interpret(_, session, proposal, request):
        assert request.content == message
        return monitoring.FollowupIntent(
            action=action,
            confirmation=confirmation,
            reply="Revisemos el alcance.",
            since=None,
            until=None,
            keywords=None,
            live_clauses=None,
            max_tweets=max_tweets,
        )

    executed = []

    def execute(_, session, proposal):
        executed.append(proposal.id)
        return monitoring.PilotResult(
            topics=[], assignments=[], stats={"status": "succeeded"}, trace={}
        )

    monkeypatch.setattr(monitoring.MonitoringService, "_followup_intent", interpret)
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", execute)
    request = {"id": str(uuid4()), "proposal_id": proposal_id, "content": message}
    response = client.post(f"{path}/turns", json=request)
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == expected
    assert executed == ([proposal_id] if expected == "completed" else [])
    if max_tweets is not None:
        assert result["proposal"]["id"] != proposal_id
        assert result["proposal"]["scope"]["max_tweets"] == max_tweets
    else:
        assert result["proposal"]["id"] == proposal_id
    assert client.post(f"{path}/turns", json=request).json() == result
    assert len(executed) == int(expected == "completed")


def test_conversation_updates_download_budget_and_accepts_revised_plan(client, monkeypatch):
    import json

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    state = client.post("/api/sessions", json={"source": "twitterapi"}).json()
    path = f"/api/sessions/{state['id']}"
    original = client.post(
        f"{path}/messages", json={"content": "Reacciones al debate", "keywords": ["debate"]}
    ).json()
    old_id = original["proposal"]["id"]
    executed = []
    calls = []

    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            message = json.loads(user)
            assert task == "orchestrate"
            assert message["context"]["editable_limits"]["max_download_requests"] == 100
            calls.append(message["message"])
            return schema(
                action="revise",
                reply="Ajusté el límite de solicitudes.",
                since=None,
                until=None,
                keywords=None,
                live_clauses=None,
                max_download_requests=101 if "101" in message["message"] else 8,
            )

    def execute(_, state, proposal):
        executed.append(proposal.live_search.max_requests)
        return monitoring.PilotResult(
            topics=[], assignments=[], stats={"status": "succeeded"}, trace={}
        )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", execute)

    def turn(text, proposal_id):
        return client.post(
            f"{path}/turns",
            json={
                "id": str(uuid4()),
                "proposal_id": proposal_id,
                "content": text,
            },
        )

    out_of_range = turn("Permitir hasta 101 solicitudes de descarga", old_id).json()
    assert out_of_range["proposal"]["id"] == old_id
    assert "1 y 100" in out_of_range["turns"][-1]["reply"]
    revised = turn("Permitir hasta 8 solicitudes de descarga", old_id).json()
    assert revised["status"] == "awaiting_approval" and executed == []
    plan = revised["proposal"]
    assert plan["id"] != old_id
    assert plan["live_search"]["max_requests"] == 8
    assert plan["live_search"]["max_cost_usd"] == pytest.approx(0.024)
    assert plan["live_search"]["max_duration_seconds"] == 78
    assert turn("Aceptar el plan", old_id).status_code == 409
    assert turn("Aceptar el plan", plan["id"]).json()["status"] == "completed"
    assert len(calls) == 2 and executed == [8]


def test_approval_rejects_changed_dataset_even_if_name_is_the_same(
    client, sample_csv, tmp_path, monkeypatch
):
    state = pilot(client)
    replacement = tmp_path / sample_csv.name
    replacement.write_bytes(sample_csv.read_bytes())
    monkeypatch.setenv("DATA_PATH", str(replacement))
    assert decide(client, state, "approve").status_code == 409
    assert client.get(f"/api/sessions/{state['id']}").json() == state


def test_live_search_preserves_paid_download_when_analysis_fails(client, monkeypatch):
    import httpx

    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    session = client.post("/api/sessions", json={"use_llm": False, "source": "twitterapi"}).json()
    state = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()
    since = state["proposal"]["scope"]["since"]

    def download(_, url, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "tweets": [{"id": "1", "createdAt": since, "text": "Debate de presidenciables"}],
                "has_next_page": False,
            },
        )

    def fail_after_download(_, *, source, keywords, since, until, **kwargs):
        assert [tweet.id for tweet in source.search(keywords, since=since, until=until)] == ["1"]
        raise RuntimeError("Simulated clustering error")

    monkeypatch.setattr(httpx.Client, "get", download)
    monkeypatch.setattr(monitoring, "run_analysis", fail_after_download)
    failed = decide(client, state, "approve").json()
    assert failed["status"] == "failed"
    assert failed["result"]["stats"]["status"] == "analysis_error"
    assert failed["result"]["live_coverage"]["estimated_cost_usd"] == pytest.approx(0.00015)
    assert failed["review"]["next_scope"] is None


@pytest.mark.parametrize(
    "http_status, extra, expected",
    [
        (200, {}, "no_matches"),
        (401, {}, "source_error"),
        (200, {"status": "error", "message": "Upstream unavailable"}, "source_error"),
        (200, {"error": 503}, "source_error"),
    ],
)
def test_live_search_distinguishes_empty_results_from_provider_errors(
    client, monkeypatch, http_status, extra, expected
):
    import httpx

    from foco_social.sources import twitterapi

    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setattr(twitterapi._pacer, "wait", lambda *args: True)
    session = client.post("/api/sessions", json={"use_llm": False, "source": "twitterapi"}).json()
    state = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()

    def download(_, url, **kwargs):
        return httpx.Response(
            http_status,
            request=httpx.Request("GET", url),
            json={"tweets": [], "has_next_page": False, **extra},
        )

    monkeypatch.setattr(httpx.Client, "get", download)
    finished = decide(client, state, "approve").json()
    assert finished["execution_step"] is None
    assert finished["result"]["stats"]["status"] == expected
    assert bool(finished["result"]["live_coverage"]["provider_error"]) == (
        expected == "source_error"
    )
    assert finished["status"] == ("failed" if expected == "source_error" else "completed")


def test_progress_reports_retrieval_classification_and_grouping_while_running(client, monkeypatch):
    from foco_social.analysis_tools import TopicClusterer

    initial = pilot(client)
    path = f"/api/sessions/{initial['id']}"
    stages = {
        "downloading": (Event(), Event()),
        "classifying": (Event(), Event()),
        "grouping": (Event(), Event()),
    }

    def hold(stage, function):
        def wrapped(*args, **kwargs):
            observed, resume = stages[stage]
            observed.set()
            assert resume.wait(timeout=15)
            return function(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(
        monitoring.StaticSource, "search", hold("downloading", monitoring.StaticSource.search)
    )
    monkeypatch.setattr(
        monitoring.ReviewedSource, "_local", hold("classifying", monitoring.ReviewedSource._local)
    )
    monkeypatch.setattr(TopicClusterer, "split", hold("grouping", TopicClusterer.split))
    with ThreadPoolExecutor(max_workers=1) as pool:
        execution = pool.submit(decide, client, initial, "approve")
        try:
            for step, (observed, resume) in stages.items():
                assert observed.wait(timeout=15)
                running = client.get(path).json()
                assert (running["status"], running["execution_step"]) == ("running", step)
                resume.set()
        finally:
            for _, resume in stages.values():
                resume.set()
        finished = execution.result(timeout=15).json()
    assert (finished["status"], finished["execution_step"]) == ("completed", None)


def test_live_search_proposes_broader_terms_and_counts_only_additional_tweets(client, monkeypatch):
    import httpx

    from foco_social.sources import twitterapi

    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setattr(twitterapi._pacer, "wait", lambda deadline, interval: True)
    state = client.post("/api/sessions", json={"source": "twitterapi", "use_llm": False}).json()
    path = f"/api/sessions/{state['id']}"
    state = client.post(
        f"{path}/messages",
        json={"content": "Programa de Rebord", "keywords": ["Rebord América"]},
    ).json()
    scope = {
        **state["proposal"]["scope"],
        "live_clauses": [{"mode": "all", "terms": ["Rebord", "América"]}],
        "broadening_terms": ["Rebord"],
    }
    first = decide(client, state, "edit", scope=scope).json()
    queries = []

    def download(_, url, *, params, timeout):
        queries.append(params["query"])
        ids = ["1"] if len(queries) == 1 else ["1", "2", "3"]
        tweets = [
            {
                "id": tweet_id,
                "createdAt": scope["since"],
                "text": "Rebord América volvió al aire" if tweet_id != "3" else "Rebord en América",
            }
            for tweet_id in ids
        ]
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"tweets": tweets, "has_next_page": False},
        )

    monkeypatch.setattr(httpx.Client, "get", download)
    initial = decide(client, first, "approve").json()
    assert initial["status"] == "completed" and len(queries) == 1
    assert initial["review"]["next_scope"]["live_clauses"] == [{"mode": "all", "terms": ["Rebord"]}]
    followup = client.post(f"{path}/next-search").json()
    assert followup["status"] == "awaiting_approval" and len(queries) == 1
    second_scope = followup["proposal"]["scope"]
    assert [second_scope[key] for key in ("since", "until")] == [
        scope[key] for key in ("since", "until")
    ]
    completed = decide(client, followup, "approve").json()
    assert completed["status"] == "completed"
    assert queries[0].startswith("((Rebord América)) since_time:")
    assert queries[1].startswith("(Rebord) since_time:")
    assert queries[0].split(" since_time:")[1] == queries[1].split(" since_time:")[1]
    coverage = completed["result"]["live_coverage"]["queries"][0]
    assert (coverage["unique"], coverage["relevant"]) == (3, 2)
    assert (coverage["additional_unique"], coverage["additional_relevant"]) == (2, 1)


@pytest.mark.parametrize(
    "message", ["Prepará la búsqueda sugerida", "Dale, avanzá con la alternativa que sugerís"]
)
def test_chat_prepares_a_suggested_search_without_executing_it(client, monkeypatch, message):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    executed = []

    def execute(_, state, proposal):
        executed.append(proposal.id)
        return monitoring.PilotResult(
            topics=[], assignments=[], stats={"status": "succeeded"}, trace={}
        )

    def suggest(_, state, proposal, result):
        return monitoring.SearchReview(
            reason="Faltan reacciones a la votación.",
            next_scope=proposal.scope.model_copy(update={"keywords": ["voto"]}),
        )

    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert json.loads(user)["context"]["suggested_search"]["keywords"] == ["voto"]
            return schema(
                action="next_search",
                reply="",
                since=None,
                until=None,
                keywords=None,
                live_clauses=None,
            )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", execute)
    monkeypatch.setattr(monitoring.MonitoringService, "_review_search", suggest)
    session = client.post("/api/sessions", json={}).json()
    path = f"/api/sessions/{session['id']}"
    initial = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate"]}
    ).json()
    first = decide(client, initial, "approve").json()
    original = first["proposal"]["id"]
    request = {"id": str(uuid4()), "proposal_id": original, "content": message}
    prepared = client.post(f"{path}/turns", json=request).json()
    assert executed == [original]
    assert prepared["status"] == "awaiting_approval" and prepared["proposal"]["id"] != original
    assert prepared["proposal"]["scope"]["keywords"] == ["voto"]
    assert "Revisá el alcance" in prepared["turns"][-1]["reply"]
    assert prepared["turns"][-1]["proposed_search_id"] == prepared["proposal"]["id"]
    assert prepared["previous_pilots"][0]["review"] == first["review"]
    assert client.post(f"{path}/turns", json=request).json() == prepared


def test_orchestrator_reads_only_saved_rounds_and_topic_versions(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    owner = User(id=str(uuid4()), email="owner@example.com")
    monkeypatch.setitem(api.app.dependency_overrides, current_user, lambda: owner)
    created = client.post("/api/sessions", json={}).json()
    path = f"/api/sessions/{created['id']}"
    prepared = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate"]}
    ).json()
    monitor = api._monitoring(owner)
    state, revision = monitor.store.load(created["id"])
    proposal = state.proposal
    topic = monitoring.Topic(
        path="1",
        name="Transporte",
        description="",
        level=1,
        n_tweets=1,
        share_of_parent=1,
        share_of_total=1,
        sample_tweet_ids=["c", "a"],
    )
    first = monitoring.PilotResult(
        topics=[topic],
        assignments=[
            {"id": "a", "topic_path": "1", "text": "Primer mensaje"},
            {"id": "b", "topic_path": "2", "text": "Ejemplo histórico"},
        ],
        stats={},
        trace={},
        topic_versions=[
            monitoring.TopicRevision(
                id="original", topics=[topic], assignments={"a": "2", "b": "1"}
            )
        ],
    )
    state.previous_pilots = [
        monitoring.PreviousPilot(proposal=proposal.model_copy(update={"id": "first"}), result=first)
    ]
    state.result = first.model_copy(
        update={
            "assignments": [first.assignments[0], {"id": "c", "topic_path": "1", "text": "Otro"}]
        }
    )
    state.status = "completed"
    monitor.store.save(state, revision)
    requests = {
        "Conteos": {"kind": "round_metrics", "round_number": 1},
        "Compará": {"kind": "compare_rounds", "round_number": 2, "other_round_number": 1},
        "Ejemplo": {
            "kind": "topic_samples",
            "round_number": 1,
            "topic_path": "1",
            "topic_version_id": "original",
            "limit": 1,
        },
        "Otra ronda": {"kind": "round_metrics", "round_number": 12},
    }

    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            context = json.loads(user)
            assert context["context"]["saved_evidence"]["round_count"] == 2
            assert all(
                "Ejemplo histórico" not in (turn["assistant"] or "")
                for turn in context["context"]["recent_turns"]
            )
            return schema(
                action="read_evidence",
                reply="Número inventado",
                since=None,
                until=None,
                keywords=None,
                live_clauses=None,
                evidence=requests[context["message"]],
            )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    for prompt, expected in [
        ("Conteos", "2 mensajes únicos guardados"),
        ("Compará", "Mensajes en común: 1"),
        ("Ejemplo", "«Ejemplo histórico» (mensaje b)"),
        ("Otra ronda", "Rondas disponibles: 1 a 2"),
    ]:
        request = {"id": str(uuid4()), "proposal_id": prepared["proposal"]["id"], "content": prompt}
        response = client.post(f"{path}/turns", json=request)
        assert response.is_success
        saved = response.json()
        reply = saved["turns"][-1]["reply"]
        assert expected in reply and "Número inventado" not in reply and "mensaje c" not in reply
        assert saved["status"] == "completed" and saved["decisions"] == []
        assert saved["pending_analysis"] is None
        assert saved["proposal"]["id"] == proposal.id
        assert saved["result"]["assignments"] == state.result.assignments
        assert client.post(f"{path}/turns", json=request).json() == saved

    other = User(id=str(uuid4()), email="other@example.com")
    monkeypatch.setitem(api.app.dependency_overrides, current_user, lambda: other)
    assert client.post(f"{path}/turns", json=request).status_code == 404


def test_orchestrator_plans_from_message_without_search(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    calls = []

    class Planner:
        def __init__(self, settings):
            assert settings.llm_provider == "openai"

        def structured(self, schema, system, user, *, task):
            calls.append((user, task))
            return schema(
                theme="Debate presidencial",
                keywords=["debate"],
                since=None,
                until=None,
                reason="Identificar temas del debate.",
            )

    monkeypatch.setattr(monitoring, "LLM", Planner)
    monkeypatch.setattr(
        monitoring, "run_analysis", lambda *a, **k: pytest.fail("Buscó sin aprobación")
    )
    state = client.post("/api/sessions", json={}).json()
    result = client.post(
        f"/api/sessions/{state['id']}/messages", json={"content": "Quiero monitorear el debate"}
    ).json()
    assert calls == [("Quiero monitorear el debate", "orchestrate")]
    assert result["status"] == "awaiting_approval"
    assert result["proposal"]["scope"]["keywords"] == ["debate"]
    assert result["proposal"]["models"]["label_topics"].startswith("openai:")
    assert result["proposal"]["max_llm_calls"] > 0


def test_orchestrator_reviews_each_round_and_waits_for_new_approval(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    rounds = []
    reviews = []

    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert schema is monitoring.SearchReviewIntent and task == "orchestrate"
            evidence = json.loads(user)
            reviews.append(evidence)
            if not evidence["previous"]:
                return schema(
                    action="reformulate", reason="Falta la reacción al voto.", keywords=["voto"]
                )
            return schema(action="close", reason="Las dos rondas cubren el debate y la votación.")

    def execute(_, state, proposal):
        rounds.append(proposal.scope.keywords)
        return monitoring.PilotResult(
            topics=[],
            assignments=[],
            stats={"status": "succeeded", "n_tweets": 18},
            trace={"cost_usd": 0, "cost_complete": True},
            coverage=monitoring.Coverage(
                retrieved=24,
                duplicates=0,
                included=18,
                relevance={"relevant": 18, "irrelevant": 6, "uncertain": 0},
                retrieved_by_keyword={},
                included_by_keyword={},
                classified_by_model=24,
            ),
        )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", execute)
    state = client.post("/api/sessions", json={}).json()
    path = f"/api/sessions/{state['id']}"
    planned = client.post(
        f"{path}/messages", json={"content": "Debate y votación", "keywords": ["debate"]}
    ).json()
    assert rounds == reviews == []
    completed = decide(client, planned, "approve").json()
    assert completed["status"] == "completed"
    assert completed["review"]["next_scope"]["keywords"] == ["voto"]
    assert completed["review"]["trace"]["status"] == "succeeded"
    assert completed["review"]["trace_spans"][0]["name"] == "review_search"
    assert reviews[0]["current"]["relevance"]["included"] == 18
    assert rounds == [["debate"]]

    next_plan = client.post(f"{path}/next-search").json()
    assert next_plan["status"] == "awaiting_approval" and rounds == [["debate"]]
    assert decide(client, planned, "approve").json() == next_plan
    final = decide(client, next_plan, "approve").json()
    assert rounds == [["debate"], ["voto"]]
    assert reviews[1]["previous"][0]["scope"]["keywords"] == ["debate"]
    assert final["review"]["next_scope"] is None
    assert final["review"]["reason"].startswith("Las dos rondas")
    assert client.get(path).json() == final


@pytest.mark.parametrize("behavior", ["repeated", "provider_failure", "exhausted"])
def test_search_review_falls_back_with_completed_results(client, monkeypatch, behavior):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    settings = api._settings().model_copy(update={"max_cost_usd": 0.01})
    service = monitoring.MonitoringService(store=None, settings=settings)
    scope = monitoring.PilotScope(theme="Debate presidencial", keywords=["debate"])
    state = monitoring.MonitoringSession(
        id="test", created_at=datetime.now(timezone.utc), use_llm=True, status="completed"
    )
    proposal = service._proposal(state, scope, "Buscar debate.")

    class Orchestrator:
        def __init__(self, settings):
            assert behavior != "exhausted"

        def structured(self, schema, system, user, *, task):
            if behavior == "provider_failure":
                raise RuntimeError("provider unavailable")
            return schema(action="reformulate", reason="Repetir.", keywords=["DEBATE"])

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    result = monitoring.PilotResult(
        topics=[],
        assignments=[],
        stats={"status": "no_matches", "n_tweets": 0},
        trace={"cost_usd": 0.01 if behavior == "exhausted" else 0, "cost_complete": True},
        coverage=monitoring.Coverage(
            retrieved=0,
            duplicates=0,
            included=0,
            relevance={},
            retrieved_by_keyword={},
            included_by_keyword={},
            classified_by_model=0,
        ),
    )
    review = service._review_search(state, proposal, result)
    if behavior == "exhausted":
        assert review is None
    else:
        assert review.next_scope is None and review.trace["status"] == "degraded"
    assert result.stats["status"] == "no_matches"


def test_reclassification_reuses_saved_corpus_and_requires_own_approval(client, monkeypatch):
    initial = pilot(client)
    state = decide(client, initial, "approve").json()
    path = f"/api/sessions/{state['id']}"
    body = {"kind": "reclassify", "classification": "local"}
    monkeypatch.setattr(
        monitoring.StaticSource, "search", lambda *a, **k: pytest.fail("Consultó la fuente")
    )
    response = client.post(f"{path}/analysis-actions", json=body)
    assert response.status_code == 200
    pending = response.json()
    action = pending["pending_analysis"]
    assert pending["status"] == "awaiting_approval" and pending["result"] == state["result"]
    assert action["estimated_llm_cost_usd"] == 0 and action["messages"] > 0
    assert client.post(f"{path}/analysis-actions", json=body).status_code == 409
    rejected = client.post(
        f"{path}/decisions", json={"proposal_id": action["id"], "action": "reject"}
    ).json()
    assert rejected["status"] == "completed" and rejected["result"] == state["result"]
    assert rejected["analysis_executions"][0]["status"] == "rejected"
    new_action = client.post(f"{path}/analysis-actions", json=body).json()["pending_analysis"]
    decision = {"proposal_id": new_action["id"], "action": "approve"}
    approved = client.post(f"{path}/decisions", json=decision).json()
    assert approved["status"] == "completed" and approved["pending_analysis"] is None
    assert approved["result"]["topic_version_id"] == new_action["id"]
    assert approved["result"]["topic_versions"][0]["id"] == state["proposal"]["id"]
    assert approved["result"]["trace"] == state["result"]["trace"]
    assert approved["analysis_executions"][-1]["status"] == "completed"
    assert client.post(f"{path}/decisions", json=decision).json() == approved
    assert client.get(path).json() == approved


def test_split_action_is_bound_to_the_result_and_keeps_previous_version(client, monkeypatch):
    from foco_social.monitoring import Topic

    messages = [
        f"{category} {category} {category} {variant}"
        for category in ("transporte tren estación", "escuela aula docente")
        for variant in ("propuesta", "planificación", "proyecto")
        for _ in range(2)
    ]
    fake_result = monitoring.PilotResult(
        topics=[
            Topic(
                path="1",
                name="Servicios",
                description="",
                level=1,
                n_tweets=12,
                share_of_parent=1,
                share_of_total=1,
            )
        ],
        assignments=[
            {"id": str(i), "text": message, "topic_path": "1", "topic": "Servicios", "subtopic": ""}
            for i, message in enumerate(messages)
        ],
        stats={"status": "succeeded", "n_tweets": 12},
        trace={"cost_usd": 0, "llm_calls": 0, "cost_complete": True},
    )
    monkeypatch.setattr(monitoring.MonitoringService, "_execute", lambda *args: fake_result)
    planned = pilot(client)
    initial = decide(client, planned, "approve").json()
    path = f"/api/sessions/{initial['id']}"
    assert (
        client.post(
            f"{path}/analysis-actions", json={"kind": "split_topic", "topic_path": "99"}
        ).status_code
        == 409
    )
    split = client.post(
        f"{path}/analysis-actions", json={"kind": "split_topic", "topic_path": "1"}
    ).json()
    execution_id = split["pending_analysis"]["id"]
    assert split["result"] == initial["result"]
    decision = {"proposal_id": execution_id, "action": "approve"}
    refined = client.post(f"{path}/decisions", json=decision).json()
    assert refined["analysis_executions"][-1]["status"] == "completed"
    assert {topic["path"] for topic in refined["result"]["topics"]} == {"1", "1.1", "1.2"}
    assert refined["result"]["topic_versions"][0]["id"] == initial["proposal"]["id"]
    assert refined["summary"]["rounds"][0]["unique_messages"] == 12
    assert client.post(f"{path}/decisions", json=decision).json() == refined


def test_session_budget_stops_live_search_before_any_download(client, monkeypatch):
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setenv("MONITORING_MAX_COST_USD", "0.005")
    monkeypatch.setattr(
        monitoring, "run_analysis", lambda *a, **k: pytest.fail("Buscó fuera de presupuesto")
    )
    draft = client.post(
        "/api/sessions", json={"use_llm": False, "source": "auto", "max_cost_usd": 1}
    ).json()
    path = f"/api/sessions/{draft['id']}"
    state = client.post(
        f"{path}/messages", json={"content": "Debate", "keywords": ["debate"]}
    ).json()
    assert state["summary"]["limit_usd"] == state["summary"]["remaining_usd"] == 0.005
    assert state["proposal"]["live_search"]["max_cost_usd"] == 0.015
    denied = decide(client, state, "approve")
    assert denied.status_code == 409 and "saldo" in denied.json()["detail"]
    unchanged = client.get(path).json()
    assert unchanged["status"] == "awaiting_approval" and unchanged["decisions"] == []
    smaller = decide(
        client, state, "edit", scope={**state["proposal"]["scope"], "max_download_requests": 1}
    ).json()
    assert smaller["proposal"]["live_search"]["max_cost_usd"] == 0.003


def test_session_records_cost_for_planning_and_stops_before_search(client, monkeypatch):
    from foco_social.observability import get_tracer

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    monkeypatch.setenv("LLM_PRICES", '{"synthetic": [1.0, 1.0]}')

    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            tracer = get_tracer()
            with tracer.span("llm.orchestrate", "llm") as span:
                tracer.record_usage(span, "openai", "synthetic", 5100, 0)
            return schema(
                theme="Debate", keywords=["debate"], since=None, until=None, reason="Buscar."
            )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    monkeypatch.setattr(
        monitoring, "run_analysis", lambda *a, **k: pytest.fail("Buscó fuera de presupuesto")
    )
    state = client.post("/api/sessions", json={"max_cost_usd": 0.005}).json()
    path = f"/api/sessions/{state['id']}"
    state = client.post(f"{path}/messages", json={"content": "Debate"}).json()
    assert state["summary"]["llm_cost_usd"] == 0.0051
    assert state["summary"]["remaining_usd"] == 0
    denied = client.post(
        f"{path}/turns",
        json={
            "id": str(uuid4()),
            "proposal_id": state["proposal"]["id"],
            "content": "Aprobar el plan",
        },
    ).json()
    assert "saldo" in denied["turns"][-1]["reply"]
    assert denied["decisions"] == [] and denied["status"] == "awaiting_approval"
    assert client.get(path).json()["summary"] == denied["summary"]


@pytest.mark.parametrize(
    ("content", "search_kind", "since", "until", "hours", "expected"),
    [
        (
            "¿Qué pasó en el programa del domingo?",
            "event",
            "2026-11-29T03:00:00Z",
            "2026-11-30T03:00:00Z",
            None,
            ("2026-11-29T03:00:00Z", "2026-11-30T03:00:00Z"),
        ),
        (
            "Quiero ver las reacciones al anuncio que acaba de salir",
            "event",
            None,
            None,
            4,
            ("2026-11-30T02:08:00Z", "2026-11-30T06:08:00Z"),
        ),
        (
            "Qué pasó con la interrupción reciente",
            "event",
            None,
            None,
            None,
            ("2026-11-30T00:08:00Z", "2026-11-30T06:08:00Z"),
        ),
        (
            "Seguí la conversación electoral",
            "ongoing",
            None,
            None,
            None,
            ("2026-11-23T06:08:00Z", "2026-11-30T06:08:00Z"),
        ),
        (
            "Buscá las primeras tres horas del anuncio",
            "event",
            "2026-11-29T21:00:00Z",
            None,
            3,
            ("2026-11-29T21:00:00Z", "2026-11-30T00:00:00Z"),
        ),
        (
            "Buscá solo el próximo domingo",
            "event",
            "2026-12-06T03:00:00Z",
            "2026-12-07T03:00:00Z",
            None,
            None,
        ),
    ],
)
def test_live_orchestrator_uses_the_proposed_period_before_approval(
    client, monkeypatch, content, search_kind, since, until, hours, expected
):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 30, 6, 8, tzinfo=timezone.utc).astimezone(tz)

    class Planner:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            assert task == "orchestrate" and user == content
            assert "2026-11-30T03:08:00-03:00 (America/Argentina/Buenos_Aires)" in system
            return schema(
                theme="Programa y reacciones",
                keywords=["debate"],
                since=since,
                until=until,
                search_kind=search_kind,
                window_hours=hours,
                reason="Buscar reacciones.",
                period_reason="Ventana ajustada a la situación.",
            )

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setattr(monitoring, "datetime", Clock)
    monkeypatch.setattr(monitoring, "LLM", Planner)
    monkeypatch.setattr(
        monitoring, "run_analysis", lambda *a, **k: pytest.fail("Buscó sin aprobación")
    )
    state = client.post("/api/sessions", json={"source": "twitterapi"}).json()
    result = client.post(
        f"/api/sessions/{state['id']}/messages",
        json={"content": content, "time_zone": "America/Argentina/Buenos_Aires"},
    ).json()
    if expected is None:
        assert result["status"] == "failed" and "horas transcurridas" in result["error"]
        return
    assert result["status"] == "awaiting_approval"
    proposal = result["proposal"]
    assert (proposal["scope"]["since"], proposal["scope"]["until"]) == expected
    assert "Ventana ajustada a la situación." in proposal["reason"]
    assert (
        proposal["live_search"]["queries"][0]["since"],
        proposal["live_search"]["queries"][0]["until"],
    ) == expected


@pytest.mark.parametrize(
    ("settings", "use_llm", "expected", "model"),
    [
        ({}, True, "decisions", "openai:decisions/gpt-6-luna"),
        (
            {
                "LLM_TASKS": '{"classify_tweets":{"provider":"google_genai","model":"gemini-flash"}}',
                "GOOGLE_API_KEY": "fake-google-key",
            },
            True,
            "decisions",
            "google_genai:decisions/gemini-decision-1",
        ),
        (
            {"LLM_BASE_URL": "http://127.0.0.1:9999/v1"},
            True,
            "structured",
            "openai:test-model",
        ),
        (
            {
                "LLM_TASKS": '{"classify_tweets":{"provider":"anthropic","model":"claude-haiku"}}',
                "ANTHROPIC_API_KEY": "fake-anthropic-key",
            },
            True,
            "structured",
            "anthropic:claude-haiku",
        ),
        (
            {"LLM_TASKS": '{"classify_tweets":{"provider":"google_genai","model":"gemini-flash"}}'},
            True,
            "local",
            None,
        ),
        ({}, False, "local", None),
    ],
)
def test_new_plan_defaults_to_first_configured_classifier(
    client, monkeypatch, settings, use_llm, expected, model
):
    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "LLM_TASKS", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    state = client.post("/api/sessions", json={"use_llm": use_llm}).json()
    state = client.post(
        f"/api/sessions/{state['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()
    assert state["status"] == "awaiting_approval" and state["result"] is None
    proposal = state["proposal"]
    assert proposal["scope"]["classification"] == proposal["classification_options"][0] == expected
    assert proposal["models"].get("classify_tweets") == model
    if expected != "local":
        scope = {**proposal["scope"], "classification": "local"}
        edited = decide(client, state, "edit", scope=scope).json()
        assert edited["proposal"]["scope"]["classification"] == "local"
        assert edited["proposal"]["max_llm_calls"] == proposal["max_llm_calls"] - 5


def test_decisions_is_in_the_approved_plan_and_keeps_excluded_messages_in_review(
    client, monkeypatch
):
    from foco_social import tweet_analysis
    from foco_social.schemas import Assignments, TopicLabels

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test")

    class PilotLLM:
        enabled = True
        calls = 0
        cache_hits = 0

        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            return TopicLabels(topics=[]) if task == "label_topics" else Assignments(assignments=[])

    sent = []

    def fake_decide(provider, key, evidence, questions):
        assert provider == "openai"
        sent.append(len(questions))
        return {name: "irrelevant" if name == "relevance_0" else "relevant" for name in questions}

    monkeypatch.setattr(monitoring, "LLM", PilotLLM)
    monkeypatch.setattr(tweet_analysis, "decide", fake_decide)
    state = client.post("/api/sessions", json={"use_llm": True}).json()
    state = client.post(
        f"/api/sessions/{state['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()
    assert "decisions" in state["proposal"]["classification_options"]
    scope = {**state["proposal"]["scope"], "classification": "decisions", "max_tweets": 24}
    edited = decide(client, state, "edit", scope=scope).json()
    assert edited["proposal"]["models"]["classify_tweets"] == "openai:decisions/gpt-6-luna"
    assert sent == []
    result = decide(client, edited, "approve").json()["result"]
    assert sent == [20, 4]
    assert result["coverage"]["retrieved"] == 24
    assert result["coverage"]["included"] == len(result["assignments"]) == 22
    assert sum(review["relevance"] == "irrelevant" for review in result["tweet_reviews"]) == 2


@pytest.mark.parametrize("source, maximum", [("dataset", 5000), ("twitterapi", 2000)])
def test_expanded_plan_limits_require_approval_and_reject_excess(
    client, monkeypatch, source, maximum
):
    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    session = client.post("/api/sessions", json={"use_llm": False, "source": source}).json()
    state = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()
    original_scope = state["proposal"]["scope"]
    assert original_scope["max_tweets"] == (80 if source == "twitterapi" else 100)
    scope = {**original_scope, "max_tweets": maximum}
    if source == "twitterapi":
        scope["max_download_requests"] = 100
    edited = decide(client, state, "edit", scope=scope)
    assert edited.status_code == 200
    body = edited.json()
    assert body["status"] == "awaiting_approval"
    assert body["result"] is None
    assert body["proposal"]["scope"]["max_tweets"] == maximum
    assert body["proposal"]["max_tweet_limit"] == maximum
    assert body["proposal"]["max_classified"] == 2000
    assert body["proposal"]["classification_batch_size"] == 20
    if source == "twitterapi":
        assert body["proposal"]["live_search"]["max_requests"] == 100
        assert body["proposal"]["live_search"]["max_cost_usd"] == pytest.approx(0.3)
        assert body["proposal"]["live_search"]["max_duration_seconds"] == 630
    assert (
        decide(client, body, "edit", scope={**scope, "max_tweets": maximum + 1}).status_code == 422
    )


def test_discontinued_search_does_not_suggest_another_attempt(client, monkeypatch):
    import httpx

    from foco_social.sources import twitterapi

    monkeypatch.setenv("TWITTERAPI_IO_API_KEY", "fake-tweet-test")
    monkeypatch.setattr(twitterapi._pacer, "wait", lambda *args: True)
    session = client.post("/api/sessions", json={"use_llm": False, "source": "twitterapi"}).json()
    state = client.post(
        f"/api/sessions/{session['id']}/messages",
        json={"content": "Debate presidencial", "keywords": ["debate"]},
    ).json()

    def download(_, url, **kwargs):
        return httpx.Response(
            410, request=httpx.Request("GET", url), json={"code": "service_discontinued"}
        )

    monkeypatch.setattr(httpx.Client, "get", download)
    finished = decide(client, state, "approve").json()
    assert finished["result"]["stats"]["status"] == "source_error"
    assert finished["review"]["next_scope"] is None
    assert "TwitterAPI.io" in finished["review"]["reason"]
