"""Búsqueda y agrupamiento de tweets para el grafo y otros consumidores."""

import logging
import zlib
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from foco_social import prompts
from foco_social.clustering import top_terms
from foco_social.config import Settings
from foco_social.llm import LLM
from foco_social.observability import BudgetExceeded, get_tracer
from foco_social.schemas import Assignments, Topic, TopicLabels, Tweet
from foco_social.sources import TweetSource
from foco_social.sources.static import normalize
from foco_social.topic_models import (
    TopicFit,
    fit_presplit,
    fit_subtopics,
    fit_topics,
    subtopic_method,
)

log = logging.getLogger(__name__)
MIN_TWEETS_TO_GROUP = 12


class NoTweetsFound(ValueError):
    pass


@dataclass
class SearchResult:
    tweets: list[Tweet]
    hits: dict[str, int]


def search_tweets(
    source: TweetSource,
    keywords: list[str],
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 2000,
) -> SearchResult:
    """Busca en la fuente y cuenta coincidencias dentro del lote devuelto."""
    with get_tracer().span("search", "retrieval", source=type(source).__name__) as span:
        span.set_input(
            keywords=", ".join(keywords),
            since=str(since or ""),
            until=str(until or ""),
            limit=limit,
        )
        tweets = source.search(keywords, since=since, until=until, limit=limit)
        span.set_output(n_tweets=len(tweets), hit_limit=len(tweets) >= limit)
    log.info("Recuperados %d mensajes", len(tweets))
    return SearchResult(tweets, count_hits(keywords, tweets))


def count_hits(keywords: list[str], tweets: list[Tweet]) -> dict[str, int]:
    """Cuántos mensajes contienen cada keyword (mismo criterio que la búsqueda)."""
    texts = [normalize(t.text) for t in tweets]
    return {k: sum(normalize(k).strip() in t for t in texts) for k in keywords}


def format_tweet(tweet: Tweet) -> str:
    text = " ".join(tweet.text.split())
    return f"[{tweet.likes} likes, autor con {tweet.author_followers} seguidores] {text}"


@dataclass
class TopicSplit:
    topics: list[Topic]
    members_by_path: dict[str, list[str]]
    presplit: dict[str, int]

    @property
    def assignments(self) -> dict[str, str]:
        return {
            tweet_id: path for path, members in self.members_by_path.items() for tweet_id in members
        }


class TopicClusterer:
    """Divide un corpus en un solo nivel de tópicos."""

    def __init__(
        self,
        llm: LLM,
        settings: Settings,
        min_tweets_to_split: int = MIN_TWEETS_TO_GROUP,
        samples_per_cluster: int = 8,
        ambiguous_quantile: float = 0.15,
        assign_batch_size: int = 40,
    ):
        self.llm = llm
        self.settings = settings
        self.min_tweets_to_split = min_tweets_to_split
        self.samples_per_cluster = samples_per_cluster
        self.ambiguous_quantile = ambiguous_quantile
        self.assign_batch_size = assign_batch_size

    def split(
        self,
        tweets: list[Tweet],
        *,
        theme: str,
        n_topics: int | None = None,
        parent_path: str = "",
        parent_name: str | None = None,
        level: int = 1,
        total_tweets: int | None = None,
        presplit: dict[str, int] | None = None,
        min_subtopic_messages: int | None = None,
        prepared_fit: TopicFit | None = None,
    ) -> TopicSplit | None:
        """Devuelve una división y sus asignaciones locales, o None si no se puede dividir.

        total_tweets permite calcular la proporción sobre todo el corpus al dividir un
        tópico. presplit permite reutilizar los grupos finos de BERTopic.
        """
        tracer = get_tracer()
        if len(tweets) < self.min_tweets_to_split:
            tracer.event("not_split", reason="pocos mensajes", n_tweets=len(tweets))
            return None

        ids = [t.id for t in tweets]
        texts = [t.text for t in tweets]
        presplit = presplit or {}
        use_presplit = level > 1 and all(i in presplit for i in ids)
        method = (
            "presplit"
            if use_presplit
            else subtopic_method(self.settings)
            if level > 1
            else self.settings.topic_model
        )
        fit = prepared_fit
        if fit is None:
            with tracer.span(f"fit.{method}", "clustering", method=method) as span:
                span.set_input(n_texts=len(texts), k=n_topics if n_topics is not None else "auto")
                if use_presplit:
                    fit = fit_presplit(texts, [presplit[i] for i in ids], n_topics, self.settings)
                elif level > 1:
                    fit = fit_subtopics(
                        texts, n_topics, self.settings, min_cluster_size=min_subtopic_messages
                    )
                elif min_subtopic_messages is not None:
                    fit = fit_topics(
                        texts, n_topics, self.settings, min_cluster_size=min_subtopic_messages
                    )
                else:
                    fit = fit_topics(texts, n_topics, self.settings)
                if fit is not None:
                    _, sizes = np.unique(fit.labels, return_counts=True)
                    span.set_output(
                        n_clusters=len(sizes),
                        sizes=", ".join(str(s) for s in sorted(sizes, reverse=True)),
                        zero_confidence=int((fit.confidence == 0).sum()),
                    )
        if fit is None or len(set(fit.labels.tolist())) < 2:
            tracer.event("not_split", reason="sin estructura suficiente", n_tweets=len(ids))
            return None
        if (
            min_subtopic_messages is not None
            and np.unique(fit.labels, return_counts=True)[1].min() < min_subtopic_messages
        ):
            tracer.event("not_split", reason="subtópico con pocos mensajes")
            return None

        names = self._label(theme, parent_path, parent_name, tweets, fit.labels)
        labels = self._reassign_ambiguous(fit.confidence, fit.labels, texts, names)
        cluster_ids, sizes = np.unique(labels, return_counts=True)
        if min_subtopic_messages is not None and (
            len(sizes) < 2 or sizes.min() < min_subtopic_messages
        ):
            tracer.event("not_split", reason="subtópicos insuficientes después de la revisión")
            return None
        order = cluster_ids[np.argsort(-sizes, kind="stable")]
        prefix = f"{parent_path}." if parent_path else ""
        total = len(tweets) if total_tweets is None else total_tweets
        topics = []
        members_by_path: dict[str, list[str]] = {}
        for rank, cid in enumerate(order, start=1):
            path = f"{prefix}{rank}"
            members = [tweets[j] for j in np.flatnonzero(labels == cid)]
            name, description = names[int(cid)]
            topics.append(
                Topic(
                    path=path,
                    name=name,
                    description=description,
                    level=level,
                    n_tweets=len(members),
                    share_of_parent=len(members) / len(tweets),
                    share_of_total=len(members) / total,
                    sample_tweet_ids=self._top_by_engagement(members, 3),
                )
            )
            members_by_path[path] = [tweet.id for tweet in members]

        log.info(
            "Nivel %d%s: %d tópicos",
            level,
            f" (dentro de {parent_path} {parent_name})" if parent_path else "",
            len(topics),
        )
        finer_groups = {} if fit.sublabels is None else dict(zip(ids, fit.sublabels.tolist()))
        return TopicSplit(topics, members_by_path, finer_groups)

    def _label(
        self,
        theme: str,
        parent_path: str,
        parent_name: str | None,
        tweets: list[Tweet],
        labels: np.ndarray,
    ) -> dict[int, tuple[str, str]]:
        terms = top_terms([t.text for t in tweets], labels)
        label = "Subtópico" if parent_path else "Tópico"
        fallback = {
            c: (f"{label} {index}", "Términos: " + ", ".join(terms[c]))
            for index, c in enumerate(sorted(terms), start=1)
        }
        if not self.llm.enabled:
            return fallback

        rng = np.random.default_rng(self.settings.seed + zlib.crc32(parent_path.encode()))
        clusters = []
        for c in sorted(terms):
            members = [t for t, lab in zip(tweets, labels) if lab == c]
            clusters.append(
                {
                    "cluster_id": c,
                    "size": len(members),
                    "terms": terms[c],
                    "samples": [format_tweet(t) for t in self._sample(members, rng)],
                }
            )
        try:
            result = self.llm.structured(
                TopicLabels,
                prompts.LABEL_SYSTEM,
                prompts.label_user(theme, parent_name, clusters),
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
    def _top_by_engagement(tweets: list[Tweet], n: int) -> list[str]:
        return [t.id for t in sorted(tweets, key=lambda t: (-(t.likes + t.retweets), t.id))[:n]]
