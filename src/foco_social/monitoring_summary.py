"""Aporte marginal de las rondas y costos observados de una sesión."""

from dataclasses import dataclass

from pydantic import BaseModel

from foco_social.schemas import Topic
from foco_social.sources.static import normalize
from foco_social.sources.twitterapi import LiveCoverage
from foco_social.tweet_analysis import Coverage, TweetReview


@dataclass
class RoundEvidence:
    id: str
    topics: list[Topic]
    messages: list[dict[str, str]]
    reviews: list[TweetReview]
    coverage: Coverage | None
    live: LiveCoverage | None
    trace: dict


class RoundContribution(BaseModel):
    search_id: str
    unique_messages: int
    new_messages: int
    new_relevant: int | None
    new_topic_labels: list[str]
    coverage_gap: str | None


class MonitoringSummary(BaseModel):
    rounds: list[RoundContribution]
    unique_messages: int
    unique_relevant: int
    llm_cost_usd: float
    download_cost_usd: float
    exploration_cost_usd: float = 0
    known_total_usd: float
    llm_calls: int
    cost_complete: bool
    limit_usd: float | None
    remaining_usd: float | None


_GAPS = {
    "tweet_limit": "Se alcanzó el límite de mensajes.",
    "request_limit": "Se alcanzó el límite de solicitudes.",
    "time_limit": "Se alcanzó el límite de tiempo.",
    "provider_error": "Falló parte de la descarga.",
    "no_progress": "La descarga dejó de encontrar mensajes nuevos.",
}


def summarize_session(
    rounds: list[RoundEvidence],
    additional_traces: list[dict],
    limit_usd: float | None,
    exploration_cost_usd: float = 0,
) -> MonitoringSummary:
    seen, relevant, topic_labels = set(), set(), set()
    contributions = []
    for item in rounds:
        ids = {row["id"] for row in item.messages} | {review.id for review in item.reviews}
        relevant_ids = {review.id for review in item.reviews if review.relevance == "relevant"}
        names = {normalize(topic.name): topic.name for topic in item.topics if topic.level == 1}
        gaps = []
        if item.live and item.live.partial:
            gaps.append(_GAPS.get(item.live.reason, "La descarga tuvo cobertura parcial."))
        if item.coverage and not item.coverage.included:
            gaps.append("La ronda no aportó mensajes para agrupar.")
        elif item.coverage and item.coverage.included * 2 < item.coverage.retrieved:
            gaps.append("Menos de la mitad de los mensajes entró al análisis.")
        contributions.append(
            RoundContribution(
                search_id=item.id,
                unique_messages=len(ids),
                new_messages=len(ids - seen),
                new_relevant=len(relevant_ids - relevant) if item.reviews else None,
                new_topic_labels=[label for key, label in names.items() if key not in topic_labels],
                coverage_gap=" ".join(gaps) or None,
            )
        )
        seen.update(ids)
        relevant.update(relevant_ids)
        topic_labels.update(names)
    traces = [*[item.trace for item in rounds], *additional_traces]
    llm_cost = round(sum(trace.get("cost_usd", 0) or 0 for trace in traces), 6)
    download_cost = round(sum(item.live.estimated_cost_usd for item in rounds if item.live), 6)
    total = round(llm_cost + download_cost + exploration_cost_usd, 6)
    complete = all(trace.get("cost_complete") is True for trace in traces)
    return MonitoringSummary(
        rounds=contributions,
        unique_messages=len(seen),
        unique_relevant=len(relevant),
        llm_cost_usd=llm_cost,
        download_cost_usd=download_cost,
        exploration_cost_usd=exploration_cost_usd,
        known_total_usd=total,
        llm_calls=sum(trace.get("llm_calls", 0) or 0 for trace in traces),
        cost_complete=complete,
        limit_usd=limit_usd,
        remaining_usd=round(max(0, limit_usd - total), 6)
        if complete and limit_usd is not None
        else None,
    )
