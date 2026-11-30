"""Nodos del grafo. Cada nodo recibe el estado y devuelve solo las claves que modifica."""

import logging
import zlib
from datetime import datetime

import numpy as np

from foco_social import prompts
from foco_social.clustering import SPANISH_STOPWORDS, frequent_terms, top_terms
from foco_social.config import Settings
from foco_social.graph.state import AgentState, PendingSplit
from foco_social.llm import LLM
from foco_social.observability import BudgetExceeded, get_tracer
from foco_social.schemas import (
    Assignments,
    KeywordPlan,
    SearchPlan,
    Topic,
    TopicLabels,
    Tweet,
)
from foco_social.sources import TweetSource
from foco_social.sources.static import normalize
from foco_social.topic_models import fit_presplit, fit_topics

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


def count_hits(keywords: list[str], tweets: list[Tweet]) -> dict[str, int]:
    """Cuántos mensajes contienen cada keyword (mismo criterio que la búsqueda)."""
    texts = [normalize(t.text) for t in tweets]
    return {k: sum(normalize(k).strip() in t for t in texts) for k in keywords}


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

    samples = [Nodes._format(t) for t in tweets[:PROBE_SAMPLES]]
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
    ):
        self.source = source
        self.llm = llm
        self.settings = settings
        self.min_tweets_to_split = min_tweets_to_split
        self.samples_per_cluster = samples_per_cluster
        self.ambiguous_quantile = ambiguous_quantile
        self.assign_batch_size = assign_batch_size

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
        limit = state.get("max_tweets", 2000)
        with get_tracer().span("search", "retrieval", source=type(self.source).__name__) as span:
            span.set_input(
                keywords=", ".join(state["keywords"]),
                since=str(state.get("since") or ""),
                until=str(state.get("until") or ""),
                limit=limit,
            )
            tweets = self.source.search(
                state["keywords"], since=state.get("since"), until=state.get("until"), limit=limit
            )
            span.set_output(n_tweets=len(tweets), hit_limit=len(tweets) >= limit)
        log.info("Recuperados %d mensajes", len(tweets))
        if not tweets:
            raise ValueError(f"No se encontraron mensajes para las keywords {state['keywords']}")
        ids = [t.id for t in tweets]
        plan = state.get("keyword_plan") or KeywordPlan(source="user", final=state["keywords"])
        return {
            # Qué keywords trajeron mensajes y cuáles no: se muestra en el reporte y en la web
            "keyword_plan": plan.model_copy(update={"hits": count_hits(state["keywords"], tweets)}),
            "tweets": {t.id: t for t in tweets},
            "queue": [PendingSplit(path="", name=None, tweet_ids=ids, level=1)],
            "topics": [],
            "assignments": {i: "" for i in ids},
            "presplit": {},
        }

    def split_topic(self, state: AgentState) -> dict:
        """Divide el primer elemento de la cola en (sub)tópicos y los agrega al resultado."""
        tracer = get_tracer()
        item, rest = state["queue"][0], state["queue"][1:]
        ids = item["tweet_ids"]
        if len(ids) < self.min_tweets_to_split:
            tracer.event("not_split", reason="pocos mensajes", n_tweets=len(ids))
            return {"queue": rest}

        tweets = [state["tweets"][i] for i in ids]
        texts = [t.text for t in tweets]
        k = state.get("n_topics") if item["level"] == 1 else state.get("n_subtopics")

        presplit = state.get("presplit", {})
        use_presplit = item["level"] > 1 and all(i in presplit for i in ids)
        method = "presplit" if use_presplit else self.settings.topic_model
        with tracer.span(f"fit.{method}", "clustering", method=method) as span:
            span.set_input(n_texts=len(texts), k=k if k is not None else "auto")
            if use_presplit:
                fit = fit_presplit(texts, [presplit[i] for i in ids], k, self.settings)
            else:
                fit = fit_topics(texts, k, self.settings)
            if fit is not None:
                _, sizes = np.unique(fit.labels, return_counts=True)
                span.set_output(
                    n_clusters=len(sizes),
                    sizes=", ".join(str(s) for s in sorted(sizes, reverse=True)),
                    zero_confidence=int((fit.confidence == 0).sum()),
                )
        if fit is None or len(set(fit.labels.tolist())) < 2:
            tracer.event("not_split", reason="sin estructura suficiente", n_tweets=len(ids))
            return {"queue": rest}
        if fit.sublabels is not None:
            presplit = {**presplit, **dict(zip(ids, fit.sublabels.tolist()))}

        names = self._label(state["theme"], item, tweets, fit.labels)
        labels = self._reassign_ambiguous(fit.confidence, fit.labels, texts, names)

        # Numerar los clusters por tamaño (el más grande es .1)
        cluster_ids, sizes = np.unique(labels, return_counts=True)
        order = cluster_ids[np.argsort(-sizes, kind="stable")]
        prefix = f"{item['path']}." if item["path"] else ""
        assignments = dict(state["assignments"])
        new_topics, children = [], []
        for rank, cid in enumerate(order, start=1):
            path = f"{prefix}{rank}"
            members = [ids[j] for j in np.flatnonzero(labels == cid)]
            name, description = names[int(cid)]
            new_topics.append(
                Topic(
                    path=path,
                    name=name,
                    description=description,
                    level=item["level"],
                    n_tweets=len(members),
                    share_of_parent=len(members) / len(ids),
                    share_of_total=len(members) / len(state["tweets"]),
                    sample_tweet_ids=self._top_by_engagement(
                        [state["tweets"][m] for m in members], 3
                    ),
                )
            )
            assignments.update({m: path for m in members})
            if item["level"] < state.get("depth", 1):
                children.append(
                    PendingSplit(path=path, name=name, tweet_ids=members, level=item["level"] + 1)
                )

        log.info(
            "Nivel %d%s: %d tópicos",
            item["level"],
            f" (dentro de {item['path']} {item['name']})" if item["path"] else "",
            len(new_topics),
        )
        return {
            "queue": rest + children,
            "topics": state["topics"] + new_topics,
            "assignments": assignments,
            "presplit": presplit,
        }

    # --- Auxiliares -----------------------------------------------------------

    def _label(
        self, theme: str, item: PendingSplit, tweets: list[Tweet], labels: np.ndarray
    ) -> dict[int, tuple[str, str]]:
        """Nombre y descripción de cada cluster: con el LLM, o con términos TF-IDF si no hay LLM."""
        terms = top_terms([t.text for t in tweets], labels)
        fallback = {c: (", ".join(ts[:3]), "Términos: " + ", ".join(ts)) for c, ts in terms.items()}
        if not self.llm.enabled:
            return fallback

        rng = np.random.default_rng(self.settings.seed + zlib.crc32(item["path"].encode()))
        clusters = []
        for c in sorted(terms):
            members = [t for t, lab in zip(tweets, labels) if lab == c]
            clusters.append(
                {
                    "cluster_id": c,
                    "size": len(members),
                    "terms": terms[c],
                    "samples": [self._format(t) for t in self._sample(members, rng)],
                }
            )
        try:
            result = self.llm.structured(
                TopicLabels,
                prompts.LABEL_SYSTEM,
                prompts.label_user(theme, item["name"], clusters),
                task="label_topics",
            )
        except BudgetExceeded:
            get_tracer().event("degraded", step="label_topics", fallback="términos TF-IDF")
            return fallback
        except ValueError as e:  # respuesta inválida aun después de reintentar
            log.warning("No se pudieron nombrar los tópicos: %s", e)
            get_tracer().event(
                "degraded",
                step="label_topics",
                fallback="términos TF-IDF",
                reason="respuesta inválida",
            )
            return fallback
        names = dict(fallback)
        names.update(
            {t.cluster_id: (t.name, t.description) for t in result.topics if t.cluster_id in names}
        )
        return names

    def _reassign_ambiguous(
        self,
        confidence: np.ndarray,
        labels: np.ndarray,
        texts: list[str],
        names: dict[int, tuple[str, str]],
    ) -> np.ndarray:
        """Le pide al LLM que reclasifique los mensajes con menor confianza.

        Entran el `ambiguous_quantile` menos seguro y siempre los outliers (confianza 0),
        hasta `MAX_LLM_REASSIGN` mensajes por nivel.
        """
        if not self.llm.enabled:
            return labels
        tracer = get_tracer()
        threshold = max(np.quantile(confidence, self.ambiguous_quantile), 0.0)
        order = np.argsort(confidence, kind="stable")
        candidates = [i for i in order if confidence[i] <= threshold]
        cap = self.settings.max_llm_reassign
        ambiguous = candidates[:cap]
        if len(candidates) > cap:
            tracer.event(
                "max_llm_reassign_reached",
                candidates=len(candidates),
                reviewed=cap,
                skipped=len(candidates) - cap,
            )
        if not ambiguous:
            return labels

        topics = [{"cluster_id": c, "name": n, "description": d} for c, (n, d) in names.items()]
        labels = labels.copy()
        changed = 0
        for start in range(0, len(ambiguous), self.assign_batch_size):
            batch = ambiguous[start : start + self.assign_batch_size]
            try:
                result = self.llm.structured(
                    Assignments,
                    prompts.ASSIGN_SYSTEM,
                    prompts.assign_user(topics, [texts[i] for i in batch]),
                    task="reassign",
                )
            except BudgetExceeded:
                tracer.event(
                    "degraded",
                    step="reassign",
                    fallback="se conserva la asignación del clustering",
                    skipped=len(ambiguous) - start,
                )
                break
            except ValueError as e:  # respuesta inválida: ese lote queda como lo agrupó el método
                log.warning("Reasignación omitida en un lote: %s", e)
                tracer.event(
                    "degraded",
                    step="reassign",
                    fallback="se conserva la asignación del clustering",
                    reason="respuesta inválida",
                    skipped=len(batch),
                )
                continue
            for a in result.assignments:
                if 0 <= a.tweet_index < len(batch) and a.cluster_id in names:
                    i = batch[a.tweet_index]
                    changed += int(labels[i] != a.cluster_id)
                    labels[i] = a.cluster_id
        log.info("Reasignación LLM: %d ambiguos revisados, %d cambiados", len(ambiguous), changed)
        return labels

    def _sample(self, members: list[Tweet], rng: np.random.Generator) -> list[Tweet]:
        """Mitad los de más interacción, mitad al azar (con semilla) para no sesgar hacia lo viral."""
        n_top = self.samples_per_cluster // 2
        by_engagement = sorted(members, key=lambda t: (-(t.likes + t.retweets), t.id))
        top, others = by_engagement[:n_top], by_engagement[n_top:]
        n_random = min(self.samples_per_cluster - n_top, len(others))
        picked = rng.choice(len(others), size=n_random, replace=False) if n_random else []
        return top + [others[i] for i in sorted(picked)]

    @staticmethod
    def _format(t: Tweet) -> str:
        text = " ".join(t.text.split())
        return f"[{t.likes} likes, autor con {t.author_followers} seguidores] {text}"

    @staticmethod
    def _top_by_engagement(tweets: list[Tweet], n: int) -> list[str]:
        return [t.id for t in sorted(tweets, key=lambda t: (-(t.likes + t.retweets), t.id))[:n]]
