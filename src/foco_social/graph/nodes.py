"""Nodos del grafo. Cada nodo recibe el estado y devuelve solo las claves que modifica."""

import logging
from datetime import datetime

from foco_social import prompts
from foco_social.analysis_tools import (
    NoTweetsFound,
    TopicClusterer,
    count_hits,
    format_tweet,
    search_tweets,
)
from foco_social.clustering import SPANISH_STOPWORDS, frequent_terms
from foco_social.config import Settings
from foco_social.graph.state import AgentState, PendingSplit
from foco_social.llm import LLM
from foco_social.observability import BudgetExceeded, get_tracer
from foco_social.schemas import KeywordPlan, SearchPlan
from foco_social.sources import TweetSource
from foco_social.sources.static import normalize
from foco_social.topic_models import TopicFit

log = logging.getLogger(__name__)


PROBE_LIMIT = 500  # mensajes de la búsqueda de sondeo
PROBE_CANDIDATES = 40  # términos frecuentes que se le muestran al LLM
PROBE_SAMPLES = 10  # mensajes de ejemplo que se le muestran al LLM
MAX_KEYWORDS = 30  # tope de la lista ajustada


def plan_keywords(
    theme: str,
    llm: LLM,
    source: TweetSource | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    grounded: bool = True,
) -> KeywordPlan:
    """La temática (partida por comas) más las keywords que proponga el LLM.

    Con `source` y `grounded`, las keywords se basan en los datos: el LLM propone una primera
    lista, se busca con ella, y el LLM arma la lista final viendo cuántos mensajes trajo cada
    keyword y qué términos aparecen en esos mensajes. El plan devuelto registra cada paso.
    """
    seeds = list(dict.fromkeys(k.strip().lower() for k in theme.split(",") if k.strip()))
    theme_only = KeywordPlan(source="theme", proposed=seeds, final=seeds)
    if not llm.enabled:
        return theme_only
    try:
        initial = llm.structured(
            SearchPlan, prompts.PLAN_SYSTEM, prompts.plan_user(theme), task="plan_keywords"
        ).keywords
    except BudgetExceeded:
        get_tracer().event("degraded", step="plan_keywords", fallback="solo la temática")
        return theme_only
    except ValueError as e:  # respuesta inválida aun después de reintentar
        log.warning("No se pudieron proponer keywords: %s", e)
        get_tracer().event(
            "degraded",
            step="plan_keywords",
            fallback="solo la temática",
            reason="respuesta inválida",
        )
        return theme_only
    keywords = list(dict.fromkeys(seeds + initial))
    plan = KeywordPlan(source="llm", proposed=keywords, final=keywords)
    if source is None or not grounded:
        return plan
    plan = _ground_keywords(theme, plan, llm, source, since, until)
    final = list(dict.fromkeys(seeds + plan.final))
    return plan.model_copy(
        update={
            "final": final,
            "discarded": [k for k in keywords if k not in final],
            "added": [k for k in final if k not in keywords],
        }
    )


def _phrase_words(keywords: list[str], min_len: int = 5) -> list[str]:
    """Palabras sueltas de las keywords de varias palabras, sin stopwords ni números."""
    words = []
    for k in keywords:
        parts = normalize(k).replace("_", " ").split()
        if len(parts) > 1:
            words += [
                w
                for w in parts
                if len(w) >= min_len and not w.isdigit() and w not in SPANISH_STOPWORDS
            ]
    return words


def _ground_keywords(
    theme: str,
    plan: KeywordPlan,
    llm: LLM,
    source: TweetSource,
    since: datetime | None,
    until: datetime | None,
) -> KeywordPlan:
    """Busca con las keywords iniciales y le pide al LLM la lista final a partir de lo encontrado.

    Si el ajuste no es posible, devuelve el plan con las keywords iniciales (y los datos del
    sondeo, si llegó a hacerse).
    """
    tracer = get_tracer()
    keywords = plan.proposed
    # Los LLM grandes proponen frases precisas ("encuestas electorales") que casi nunca aparecen
    # tal cual: el sondeo busca también sus palabras sueltas, para ver más del tema.
    probe_terms = list(dict.fromkeys(keywords + _phrase_words(keywords)))
    with tracer.span("probe", "retrieval", source=type(source).__name__) as span:
        span.set_input(keywords=", ".join(probe_terms), limit=PROBE_LIMIT)
        tweets = source.search(probe_terms, since=since, until=until, limit=PROBE_LIMIT)
        hits = count_hits(keywords, tweets)
        candidates = frequent_terms(
            [t.text for t in tweets], exclude=keywords, n_terms=PROBE_CANDIDATES
        )
        span.set_output(
            n_tweets=len(tweets),
            no_hits=", ".join(k for k, n in hits.items() if n == 0),
            candidates=", ".join(t for t, _ in candidates),
        )
    plan = plan.model_copy(update={"probe_hits": hits, "n_probe": len(tweets)})
    if not tweets or not candidates:
        tracer.event("not_grounded", reason="la búsqueda inicial no trajo mensajes suficientes")
        return plan

    samples = [format_tweet(t) for t in tweets[:PROBE_SAMPLES]]
    try:
        final = llm.structured(
            SearchPlan,
            prompts.REFINE_SYSTEM,
            prompts.refine_user(theme, hits, len(tweets), candidates, samples),
            task="refine_keywords",
        ).keywords
    except BudgetExceeded:
        tracer.event("degraded", step="refine_keywords", fallback="keywords iniciales")
        return plan
    except ValueError as e:  # respuesta inválida: el ajuste es opcional, no corta la corrida
        log.warning("No se pudieron ajustar las keywords: %s", e)
        tracer.event("not_grounded", reason="respuesta inválida del LLM al ajustar")
        return plan

    # Los modelos chicos a veces escriben frases con guiones bajos ("buenos_aires"), que no
    # aparecen así en los mensajes. Y una keyword inicial que no trajo nada en el sondeo no va
    # a traer nada en la búsqueda real, aunque el LLM la conserve.
    def clean(k: str) -> str:
        return " ".join(k.replace("_", " ").lower().split())

    no_hits = {clean(k) for k, n in hits.items() if n == 0}
    final = [k for k in dict.fromkeys(map(clean, final)) if k and k not in no_hits]
    final = final[:MAX_KEYWORDS]
    if not final:
        return plan
    tracer.event(
        "keywords_refined",
        added=", ".join(k for k in final if k not in keywords),
        dropped=", ".join(k for k in keywords if k not in final),
    )
    return plan.model_copy(update={"source": "grounded", "final": final})


class Nodes:
    def __init__(
        self,
        source: TweetSource,
        llm: LLM,
        settings: Settings,
        min_tweets_to_split: int = 12,
        samples_per_cluster: int = 8,
        ambiguous_quantile: float = 0.15,
        assign_batch_size: int = 40,
        prepared_fit: TopicFit | None = None,
    ):
        self.source = source
        self.llm = llm
        self.settings = settings
        self.prepared_fit = prepared_fit
        self.clusterer = TopicClusterer(
            llm,
            settings,
            min_tweets_to_split,
            samples_per_cluster,
            ambiguous_quantile,
            assign_batch_size,
        )

    # --- Nodos ----------------------------------------------------------------

    def plan_queries(self, state: AgentState) -> dict:
        """Expande la temática en keywords de búsqueda (salvo que el usuario las haya dado)."""
        if state.get("keywords"):
            plan = KeywordPlan(source="user", final=state["keywords"])
        else:
            plan = plan_keywords(
                state["theme"],
                self.llm,
                source=self.source,
                since=state.get("since"),
                until=state.get("until"),
                grounded=self.settings.keyword_grounding,
            )
        log.info("Keywords: %s", plan.final)
        return {"keywords": plan.final, "keyword_plan": plan}

    def retrieve(self, state: AgentState) -> dict:
        result = search_tweets(
            self.source,
            state["keywords"],
            since=state.get("since"),
            until=state.get("until"),
            limit=state.get("max_tweets", 2000),
        )
        tweets = result.tweets
        if not tweets:
            raise NoTweetsFound(f"No se encontraron mensajes para las keywords {state['keywords']}")
        ids = [t.id for t in tweets]
        plan = state.get("keyword_plan") or KeywordPlan(source="user", final=state["keywords"])
        return {
            # Qué keywords trajeron mensajes y cuáles no: se muestra en el reporte y en la web
            "keyword_plan": plan.model_copy(update={"hits": result.hits}),
            "tweets": {t.id: t for t in tweets},
            "queue": [PendingSplit(path="", name=None, tweet_ids=ids, level=1)],
            "topics": [],
            "assignments": {i: "" for i in ids},
            "presplit": {},
        }

    def split_topic(self, state: AgentState) -> dict:
        """Divide el primer elemento de la cola en (sub)tópicos y los agrega al resultado."""
        item, rest = state["queue"][0], state["queue"][1:]
        level = item["level"]
        split = self.clusterer.split(
            [state["tweets"][i] for i in item["tweet_ids"]],
            theme=state["theme"],
            n_topics=state.get("n_topics") if level == 1 else state.get("n_subtopics"),
            parent_path=item["path"],
            parent_name=item["name"],
            level=level,
            total_tweets=len(state["tweets"]),
            presplit=state.get("presplit"),
            prepared_fit=self.prepared_fit if level == 1 else None,
        )
        if split is None:
            return {"queue": rest}

        children = []
        if level < state.get("depth", 1):
            children = [
                PendingSplit(
                    path=t.path,
                    name=t.name,
                    tweet_ids=split.members_by_path[t.path],
                    level=level + 1,
                )
                for t in split.topics
            ]
        return {
            "queue": rest + children,
            "topics": state["topics"] + split.topics,
            "assignments": {**state["assignments"], **split.assignments},
            "presplit": {**state.get("presplit", {}), **split.presplit},
        }
