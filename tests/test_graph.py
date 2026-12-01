import re

import numpy as np
import pytest

from foco_social import prompts
from foco_social.analysis_tools import TopicClusterer
from foco_social.graph.nodes import plan_keywords
from foco_social.llm import LLM
from foco_social.runner import run_analysis, save_run
from foco_social.schemas import Assignment, Assignments, SearchPlan, TopicLabel, TopicLabels
from foco_social.sources import StaticSource

KEYWORDS = ["debate", "encuesta", "fraude", "voto", "inflacion", "candidato", "campaña"]


class StubLLM(LLM):
    """Simula al LLM: respuestas fijas con la forma de cada esquema, sin llamar a la red."""

    def __init__(self, settings):
        super().__init__(settings)
        self.enabled = True
        self.requests = []

    def structured(self, schema, system, user, task=None):
        self.requests.append(schema)
        if schema is SearchPlan:
            return SearchPlan(keywords=KEYWORDS)
        if schema is TopicLabels:
            ids = [int(i) for i in re.findall(r"cluster_id=(\d+)", user)]
            return TopicLabels(
                topics=[
                    TopicLabel(cluster_id=i, name=f"Tópico {i}", description="desc") for i in ids
                ]
            )
        if schema is Assignments:
            n = len(re.findall(r"^\[\d+\]", user, flags=re.MULTILINE))
            first = int(re.search(r"cluster_id=(\d+)", user).group(1))
            return Assignments(
                assignments=[Assignment(tweet_index=i, cluster_id=first) for i in range(n)]
            )
        raise AssertionError(schema)


def test_offline_run_assigns_every_tweet(settings):
    result = run_analysis(settings, theme="elecciones", keywords=KEYWORDS, n_topics=4, depth=2)
    assert result.stats["n_tweets"] > 0
    assert len(result.assignments) == result.stats["n_tweets"]

    level1 = [t for t in result.topics if t.level == 1]
    assert len(level1) == 4
    assert sum(t.n_tweets for t in level1) == result.stats["n_tweets"]
    assert sum(t.share_of_total for t in level1) == pytest.approx(1.0)

    for parent in level1:
        children = [t for t in result.topics if t.path.startswith(parent.path + ".")]
        if children:
            assert sum(c.n_tweets for c in children) == parent.n_tweets


def test_llm_plans_labels_and_reassigns(settings):
    llm = StubLLM(settings)
    result = run_analysis(settings, theme="elecciones", n_topics=3, depth=1, llm=llm)
    assert result.keywords[0] == "elecciones" and "debate" in result.keywords
    assert all(t.name.startswith("Tópico") for t in result.topics)
    assert {SearchPlan, TopicLabels, Assignments} <= set(llm.requests)


def test_save_run_writes_outputs(settings, tmp_path):
    result = run_analysis(settings, theme="elecciones", keywords=KEYWORDS, depth=1)
    run_dir = save_run(result, settings, tmp_path / "run")
    for name in ["config.json", "topics.json", "assignments.csv", "report.md"]:
        assert (run_dir / name).exists()


def test_topic_labels_for_an_english_corpus_use_spanish(settings, monkeypatch):
    monkeypatch.setattr(
        "foco_social.analysis_tools.top_terms",
        lambda texts, labels: {0: ["election"], 1: ["health"]},
    )
    clusterer = TopicClusterer(LLM(settings), settings)
    assert clusterer._label("Election", "", None, [], np.array([])) == {
        0: ("Tópico 1", "Términos: election"),
        1: ("Tópico 2", "Términos: health"),
    }
    assert "todos los nombres y descripciones en español" in prompts.LABEL_SYSTEM


class ScriptedPlanner(StubLLM):
    """Como StubLLM, pero devuelve las listas de keywords dadas, en orden, y guarda cada
    pedido de keywords (tarea y prompt)."""

    def __init__(self, settings, *lists):
        super().__init__(settings)
        self.lists = list(lists)
        self.calls = []

    def structured(self, schema, system, user, task=None):
        if schema is not SearchPlan:
            return super().structured(schema, system, user, task)
        self.calls.append((task, user))
        return SearchPlan(keywords=self.lists.pop(0))


def test_keywords_are_grounded_in_the_data(settings):
    llm = ScriptedPlanner(
        settings,
        ["fraude", "elecciones2023"],
        # conserva una keyword sin resultados y escribe un nombre con guion bajo
        ["fraude", "elecciones2023", "Julian_Paredes"],
    )
    source = StaticSource(settings.data_path)
    plan = plan_keywords("elecciones", llm, source=source)

    assert [task for task, _ in llm.calls] == ["plan_keywords", "refine_keywords"]
    refine_prompt = llm.calls[1][1]
    # El LLM ve cuántos mensajes trajo cada keyword: las que no trajeron nada quedan en evidencia
    assert re.search(r"- fraude: [1-9]", refine_prompt)
    assert "- elecciones2023: 0" in refine_prompt
    # ...y los términos frecuentes de esos mensajes, que no repiten las keywords
    terms = refine_prompt.split("# Términos frecuentes")[1].split("#")[0]
    assert "- fraude" not in terms and re.search(r"- \w", terms)
    assert plan.final == ["elecciones", "fraude", "julian paredes"]
    # El plan registra cada paso: qué se propuso, qué trajo cada propuesta, qué cambió
    assert plan.source == "grounded"
    assert plan.proposed == ["elecciones", "fraude", "elecciones2023"]
    assert plan.probe_hits["elecciones2023"] == 0 and plan.probe_hits["fraude"] > 0
    assert plan.n_probe > 0
    assert plan.discarded == ["elecciones2023"] and plan.added == ["julian paredes"]


def test_grounding_can_be_turned_off(settings):
    llm = ScriptedPlanner(settings, ["fraude", "voto"])
    source = StaticSource(settings.data_path)
    keywords = plan_keywords("elecciones", llm, source=source, grounded=False).final
    assert [task for task, _ in llm.calls] == ["plan_keywords"]
    assert keywords == ["elecciones", "fraude", "voto"]


def test_without_hits_the_initial_keywords_are_kept(settings):
    llm = ScriptedPlanner(settings, ["zzzinexistente"])
    source = StaticSource(settings.data_path)
    keywords = plan_keywords("qqqnada", llm, source=source).final
    assert [task for task, _ in llm.calls] == ["plan_keywords"]
    assert keywords == ["qqqnada", "zzzinexistente"]


def test_run_uses_the_keyword_grounding_setting(settings):
    llm = ScriptedPlanner(settings, ["fraude"], ["fraude", "voto"])
    result = run_analysis(settings, theme="elecciones", n_topics=2, depth=1, llm=llm)
    assert result.keywords == ["elecciones", "fraude", "voto"]

    off = settings.model_copy(update={"keyword_grounding": False})
    llm = ScriptedPlanner(off, ["fraude"])
    result = run_analysis(off, theme="elecciones", n_topics=2, depth=1, llm=llm)
    assert result.keywords == ["elecciones", "fraude"]


def test_invalid_refine_response_keeps_the_initial_keywords(settings):
    class Failing(ScriptedPlanner):
        def structured(self, schema, system, user, task=None):
            if task == "refine_keywords":
                raise ValueError("Respuesta del LLM inválida")
            return super().structured(schema, system, user, task)

    llm = Failing(settings, ["fraude", "voto"])
    keywords = plan_keywords("elecciones", llm, source=StaticSource(settings.data_path)).final
    assert keywords == ["elecciones", "fraude", "voto"]


def test_probe_also_searches_the_words_of_each_phrase():
    from foco_social.graph.nodes import _phrase_words

    words = _phrase_words(
        ["encuestas electorales", "voto", "campaña_2023", "#debate", "de la urna"]
    )
    assert words == ["encuestas", "electorales", "campana"]


def test_the_plan_records_which_keywords_brought_messages(settings, tmp_path):
    # Keywords del usuario: se usan tal cual, y el plan dice cuántos mensajes trajo cada una
    result = run_analysis(
        settings, theme="elecciones", keywords=["debate", "zzzinexistente"], depth=1
    )
    plan = result.keyword_plan
    assert plan.source == "user" and plan.final == ["debate", "zzzinexistente"]
    assert plan.hits["debate"] > 0 and plan.hits["zzzinexistente"] == 0
    report = (save_run(result, settings, tmp_path / "run") / "report.md").read_text("utf-8")
    assert "Origen: escritas por el usuario" in report
    assert "**Sin resultados:** zzzinexistente" in report

    # Con LLM y ajuste: el reporte cuenta qué se descartó y qué se agregó
    llm = ScriptedPlanner(settings, ["fraude", "elecciones2023"], ["fraude", "voto"])
    result = run_analysis(settings, theme="elecciones", depth=1, llm=llm)
    assert result.keyword_plan.source == "grounded"
    assert set(result.keyword_plan.hits) == set(result.keywords)
    report = (save_run(result, settings, tmp_path / "run2") / "report.md").read_text("utf-8")
    assert "Descartadas: elecciones2023 (sin resultados)" in report
    assert "Agregadas a partir de los datos: voto" in report
