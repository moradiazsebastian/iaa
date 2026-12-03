import sys
from datetime import datetime, timezone
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from foco_social import analysis_tools, clustering, topic_models
from foco_social.analysis_tools import TopicClusterer
from foco_social.llm import LLM
from foco_social.observability import MemorySink, Tracer, use_tracer
from foco_social.schemas import Tweet


def test_default_subdivision_prefers_local_bertopic_without_downloading(settings, monkeypatch):
    expected = topic_models.TopicFit(np.array([0, 0, 1, 1]), np.ones(4))
    calls = []

    def fit(texts, n_topics, seed, model_name, *, local_files_only=False, min_cluster_size=None):
        calls.append((texts, n_topics, local_files_only))
        return expected

    monkeypatch.setattr(topic_models, "_fit_bertopic", fit)
    texts = ["economía", "inflación", "fútbol", "deportes"]
    assert topic_models.fit_subtopics(texts, None, settings) is expected
    assert calls == [(texts, None, True)]


@pytest.mark.parametrize("error", [ImportError("optional dependency"), OSError("uncached model")])
def test_missing_local_bertopic_falls_back_and_records_actual_method(settings, monkeypatch, error):
    def unavailable(*args, **kwargs):
        raise error

    monkeypatch.setattr(topic_models, "_fit_bertopic", unavailable)
    texts = ["debate presidencial economía"] * 6 + ["fútbol equipo goles"] * 6
    sink = MemorySink()
    with use_tracer(Tracer("subtopic-fallback", sink)):
        fit = topic_models.fit_subtopics(texts, 2, settings)
    assert len(fit.labels) == len(texts) and len(set(fit.labels)) == 2
    events = [span for span in sink.spans if span["name"] == "clustering_fallback"]
    assert len(events) == 1
    assert events[0]["attributes"]["actual"] == "kmeans"


@pytest.mark.parametrize(
    "root, subtopic, expected", [("lda", None, "lda"), ("kmeans", "kmeans", "kmeans")]
)
def test_explicit_method_is_preserved(settings, monkeypatch, root, subtopic, expected):
    calls = []

    def fit(texts, n_topics, selected, *, min_cluster_size=None):
        calls.append(selected.topic_model)
        return "fit"

    monkeypatch.setattr(topic_models, "fit_topics", fit)
    selected = settings.model_copy(update={"topic_model": root, "subtopic_model": subtopic})
    assert topic_models.fit_subtopics(["a", "b"], 2, selected) == "fit"
    assert calls == [expected]


@pytest.mark.parametrize("size", [4, 12, 2400])
def test_bertopic_parameters_handle_small_and_large_corpora(settings, monkeypatch, size):
    captured = {}
    bertopic = ModuleType("bertopic")
    umap = ModuleType("umap")

    def make_umap(**kwargs):
        captured["umap"] = kwargs
        return SimpleNamespace(**kwargs)

    def make_bertopic(**kwargs):
        captured["hdbscan"] = kwargs["hdbscan_model"]
        return SimpleNamespace(
            fit_transform=lambda texts, embeddings: ([i % 2 for i in range(size)], None)
        )

    bertopic.BERTopic = make_bertopic
    umap.UMAP = make_umap
    monkeypatch.setitem(sys.modules, "bertopic", bertopic)
    monkeypatch.setitem(sys.modules, "umap", umap)
    vectors = np.array([[1.0, 0.0] if i % 2 else [0.0, 1.0] for i in range(size)])
    monkeypatch.setattr(topic_models, "embed", lambda *args, **kwargs: vectors)
    fit = topic_models._fit_bertopic(["texto"] * size, 2, settings.seed)
    assert len(fit.labels) == size and len(set(fit.labels)) == 2
    assert 2 <= captured["umap"]["n_components"] <= min(5, size - 2)
    assert captured["umap"]["init"] == "random"
    assert 2 <= captured["umap"]["n_neighbors"] < size
    hdbscan = captured["hdbscan"]
    assert 3 <= hdbscan.min_cluster_size <= min(50, size)
    assert hdbscan.min_samples == 1


def test_topic_split_uses_bertopic_only_below_root(settings, monkeypatch):
    calls = []

    def fit(texts, n_topics, selected, *, min_cluster_size=None):
        calls.append(len(texts))
        return topic_models.TopicFit(np.array([0] * 6 + [1] * 6), np.ones(12))

    monkeypatch.setattr(analysis_tools, "fit_subtopics", fit)
    tweets = [
        Tweet(
            id=str(i),
            text="debate presidencial" if i < 6 else "fútbol equipo goles",
            author="test",
            created_at=datetime.now(timezone.utc),
        )
        for i in range(12)
    ]
    split = TopicClusterer(LLM(settings), settings).split(
        tweets, theme="reacciones", parent_path="1", level=2, total_tweets=24
    )
    assert calls == [12]
    assert {topic.path for topic in split.topics} == {"1.1", "1.2"}
    assert sum(topic.n_tweets for topic in split.topics) == 12
    assert sum(topic.share_of_total for topic in split.topics) == pytest.approx(0.5)


def test_default_bertopic_and_fallback_keep_minimum_child_size(settings, monkeypatch):
    observed = []

    def unavailable(*args, **kwargs):
        observed.append(kwargs["min_cluster_size"])
        raise OSError("uncached model")

    monkeypatch.setattr(topic_models, "_fit_bertopic", unavailable)
    texts = ["salud hospital guardia"] * 8 + ["escuela docentes alumnos"] * 8
    texts += ["mensaje aislado sobre elecciones"]
    fit = topic_models.fit_subtopics(texts, None, settings, min_cluster_size=3)
    assert observed == [3]
    assert np.unique(fit.labels, return_counts=True)[1].min() >= 3


def test_sentence_embeddings_are_reused_before_loading_an_offline_encoder(monkeypatch):
    loads = []
    monkeypatch.setattr(clustering, "_embedding_cache", {})

    def encoder(model_name, *, local_files_only):
        loads.append(local_files_only)
        return SimpleNamespace(encode=lambda texts, **kwargs: np.ones((len(texts), 3)))

    monkeypatch.setattr(clustering, "_sentence_model", encoder)
    first = clustering.embed(["a", "b"], "sentence-transformers", model_name="test-model")
    cached = clustering.embed(
        ["b", "a"], "sentence-transformers", model_name="test-model", local_files_only=True
    )
    assert np.array_equal(first[::-1], cached)
    assert loads == [False]
    clustering.embed(["c"], "sentence-transformers", model_name="test-model", local_files_only=True)
    assert loads == [False, True]


def test_prepared_worker_fit_is_used_without_recomputing_subtopics(settings, monkeypatch):
    monkeypatch.setattr(
        analysis_tools, "fit_subtopics", lambda *args, **kwargs: pytest.fail("worker fit discarded")
    )
    tweets = [
        Tweet(
            id=str(i),
            text="debate economía" if i < 6 else "fútbol goles",
            author="test",
            created_at=datetime.now(timezone.utc),
        )
        for i in range(12)
    ]
    fit = topic_models.TopicFit(np.array([0] * 6 + [1] * 6), np.ones(12))
    result = TopicClusterer(LLM(settings), settings).split(
        tweets,
        theme="Reacciones",
        parent_path="1",
        level=2,
        prepared_fit=fit,
        min_subtopic_messages=3,
    )
    assert result is not None and len(result.topics) == 2
