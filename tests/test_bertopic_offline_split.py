import numpy as np
import pytest

from foco_social import topic_models


def test_real_bertopic_small_split_runs_with_supplied_embeddings(settings, monkeypatch):
    pytest.importorskip("bertopic")
    rng = np.random.default_rng(42)
    vectors = rng.normal(scale=0.01, size=(12, 8))
    vectors[:6, 0] += 1
    vectors[6:, 1] += 1
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    calls = []

    def embeddings(texts, method, seed, model_name, *, local_files_only):
        calls.append(local_files_only)
        return vectors

    monkeypatch.setattr(topic_models, "embed", embeddings)
    texts = [f"Debate presidencial propuestas economía candidato {i}" for i in range(6)]
    texts += [f"Fútbol equipo goles partido jugadores torneo {i}" for i in range(6)]
    fit = topic_models.fit_subtopics(texts, 2, settings)
    assert calls == [True]
    assert len(fit.labels) == 12 and len(set(fit.labels)) == 2
    assert np.isfinite(fit.confidence).all()
    assert (fit.labels >= 0).all()
