import json
from datetime import datetime, timezone

import pytest

from foco_social import monitoring
from foco_social.config import Settings
from foco_social.llm import LLM
from foco_social.monitoring import PilotResult
from foco_social.monitoring_topics import eligible_topics
from foco_social.schemas import Topic


def topic_result(groups: int) -> PilotResult:
    texts = [
        f"{subject} {subject} {subject} {variant}"
        for subject in ["escuela docente aula", "hospital salud guardia", "tren estación andén"][
            :groups
        ]
        for variant in ["proyecto", "propuesta", "medida"]
        for _ in range(2)
    ]
    return PilotResult(
        topics=[
            Topic(
                path="1",
                name="Servicios",
                description="Debate sobre servicios públicos",
                level=1,
                n_tweets=len(texts),
                share_of_parent=1,
                share_of_total=1,
            )
        ],
        assignments=[
            {"id": str(i), "topic_path": "1", "topic": "Servicios", "subtopic": "", "text": text}
            for i, text in enumerate(texts)
        ],
        stats={"n_tweets": len(texts), "status": "succeeded"},
        trace={},
    )


@pytest.mark.parametrize("groups", [2, 3])
def test_split_uses_data_for_subtopic_count_and_preserves_original_version(groups):
    result = topic_result(groups)
    settings = Settings(llm_provider="none", embeddings="tfidf", topic_model="kmeans")
    refined = result.with_topic_split(
        path="1",
        theme="Servicios públicos",
        version_id="refined",
        original_id="first",
        created_at=datetime.now(timezone.utc),
        settings=settings,
        llm=LLM(settings),
    )
    assert refined is not None
    assert len([topic for topic in refined.topics if topic.level == 2]) == groups
    assert refined.topic_version_id == "refined"
    assert len(result.topics) == 1 and result.topic_versions == []
    assert refined.topic_versions[0].id == "first"
    assert set(refined.topic_versions[0].assignments.values()) == {"1"}
    assert len(refined.assignments) == len(result.assignments)
    assert all(row["topic_path"].startswith("1.") for row in refined.assignments)
    assert "1" not in eligible_topics(refined.topics, refined.assignments)


def test_duplicate_text_does_not_make_topic_eligible_for_another_split():
    result = topic_result(3)
    repeated = [{**row, "text": result.assignments[0]["text"]} for row in result.assignments]
    assert not eligible_topics(result.topics, repeated)


@pytest.mark.parametrize("chosen_path", ["1", "99"])
def test_autoreview_can_suggest_only_an_eligible_leaf(monkeypatch, chosen_path):
    class Orchestrator:
        def __init__(self, settings):
            pass

        def structured(self, schema, system, user, *, task):
            candidates = json.loads(user)["split_candidates"]
            assert [(item["path"], item["messages"]) for item in candidates] == [("1", 18)]
            assert candidates[0]["samples"]
            return schema(
                action="split_topic",
                reason="Salud, escuela y tren son asuntos distintos.",
                topic_path=chosen_path,
            )

    monkeypatch.setattr(monitoring, "LLM", Orchestrator)
    service = monitoring.MonitoringService(store=None, settings=Settings(llm_provider="none"))
    state = monitoring.MonitoringSession(
        id="test", created_at=datetime.now(timezone.utc), use_llm=True, status="completed"
    )
    proposal = monitoring.Proposal(
        id="p",
        scope=monitoring.PilotScope(theme="Servicios", keywords=["servicios"]),
        reason="Buscar",
        dataset="dataset",
        dataset_revision="revision",
        models={},
        max_cost_usd=None,
        max_llm_calls=0,
    )
    result = topic_result(3)
    result.coverage = monitoring.Coverage(
        retrieved=18,
        duplicates=0,
        included=18,
        relevance={},
        retrieved_by_keyword={},
        included_by_keyword={},
        classified_by_model=18,
    )
    review = service._review_search(state, proposal, result)
    assert review.split_topic_path == ("1" if chosen_path == "1" else None)
    assert len(result.topics) == 1 and result.topic_versions == []
