"""Consultas de solo lectura sobre las rondas guardadas en una sesión."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

if TYPE_CHECKING:
    from foco_social.monitoring import MonitoringSession, PilotResult, Proposal

MAX_SAMPLES = 5


class EvidenceRequest(BaseModel):
    kind: Literal["round_metrics", "compare_rounds", "topic_samples"]
    round_number: int | None = Field(None, ge=1)
    other_round_number: int | None = Field(None, ge=1)
    topic_path: (
        Annotated[str, StringConstraints(pattern=r"^\d+(\.\d+)*$", max_length=32)] | None
    ) = None
    topic_version_id: str | None = Field(None, max_length=64)
    limit: int | None = Field(None, ge=1, le=MAX_SAMPLES)


@dataclass(frozen=True)
class SavedRound:
    proposal: "Proposal"
    result: "PilotResult"

    @property
    def message_ids(self) -> set[str]:
        return {row["id"] for row in self.result.assignments} | {
            review.id for review in self.result.tweet_reviews
        }

    @property
    def topic_version_id(self) -> str:
        return self.result.topic_version_id or self.proposal.id


def saved_rounds(state: "MonitoringSession") -> list[SavedRound]:
    rounds = [SavedRound(item.proposal, item.result) for item in state.previous_pilots]
    if state.proposal is not None and state.result is not None:
        rounds.append(SavedRound(state.proposal, state.result))
    return rounds


def round_catalog(state: "MonitoringSession") -> dict:
    rounds = saved_rounds(state)
    first = max(0, len(rounds) - 5)
    return {
        "round_count": len(rounds),
        "recent_rounds": [
            {
                "number": number,
                "theme": item.proposal.scope.theme,
                "topic_version_id": item.topic_version_id,
                "topics": [{"path": t.path, "name": t.name} for t in item.result.topics[:20]],
                "previous_topic_versions": [
                    {"id": v.id, "topics": [{"path": t.path, "name": t.name} for t in v.topics[:8]]}
                    for v in item.result.topic_versions[-2:]
                ],
            }
            for number, item in enumerate(rounds[first:], start=first + 1)
        ],
    }


def read_evidence(state: "MonitoringSession", request: EvidenceRequest) -> str:
    rounds = saved_rounds(state)
    if not rounds:
        return "La sesión todavía no tiene resultados guardados para consultar."
    number = request.round_number or len(rounds)
    other = request.other_round_number
    if number > len(rounds) or (other is not None and other > len(rounds)):
        return f"Esa ronda no está guardada en esta sesión. Rondas disponibles: 1 a {len(rounds)}."
    selected = rounds[number - 1]
    if request.kind == "topic_samples":
        return _topic_samples(selected, number, request)
    if request.kind == "round_metrics":
        return _metrics(selected, number)
    if other is None or other == number:
        return "¿Con qué otra ronda guardada querés comparar los resultados?"
    base = rounds[other - 1]
    selected_ids, base_ids = selected.message_ids, base.message_ids
    return (
        f"{_metrics(base, other)}\n{_metrics(selected, number)}\n"
        f"Mensajes en común: {len(base_ids & selected_ids)}. "
        f"Mensajes de la ronda {number} que no aparecen en la ronda {other}: "
        f"{len(selected_ids - base_ids)}."
    )


def _metrics(item: SavedRound, number: int) -> str:
    result = item.result
    metrics = [
        f"{len(item.message_ids)} mensajes únicos guardados",
        f"{len({row['id'] for row in result.assignments})} agrupados",
        f"{sum(topic.level == 1 for topic in result.topics)} tópicos principales",
    ]
    reviews = {review.id: review for review in result.tweet_reviews}
    if reviews:
        relevant = sum(review.relevance == "relevant" for review in reviews.values())
        metrics.append(f"{relevant} relevantes entre {len(reviews)} evaluados")
    if result.live_coverage and result.live_coverage.partial:
        metrics.append("descarga parcial")
    return f"Ronda {number} («{item.proposal.scope.theme}»): {', '.join(metrics)}."


def _topic_samples(item: SavedRound, number: int, request: EvidenceRequest) -> str:
    path = request.topic_path
    if not path:
        return f"¿De qué tópico de la ronda {number} querés ver ejemplos?"
    result = item.result
    version_id = request.topic_version_id or item.topic_version_id
    if version_id == item.topic_version_id:
        topics = result.topics
        membership = {row["id"]: row["topic_path"] for row in result.assignments}
    else:
        version = next(
            (version for version in result.topic_versions if version.id == version_id), None
        )
        if version is None:
            return f"Esa versión de tópicos no está guardada en la ronda {number}."
        topics = version.topics
        membership = version.assignments
    topic = next((topic for topic in topics if topic.path == path), None)
    if topic is None:
        return f"El tópico {path} no figura en la versión solicitada de la ronda {number}."
    texts = {row["id"]: row.get("text", "").strip() for row in result.assignments}
    members = {
        tweet_id
        for tweet_id, topic_path in membership.items()
        if (topic_path == path or topic_path.startswith(f"{path}.")) and texts.get(tweet_id)
    }
    ids = [
        tweet_id
        for tweet_id in dict.fromkeys([*topic.sample_tweet_ids, *membership])
        if tweet_id in members
    ]
    examples = []
    for tweet_id in ids[: request.limit or 3]:
        excerpt = " ".join(texts[tweet_id].split())
        suffix = "…" if len(excerpt) > 280 else ""
        examples.append(f"«{excerpt[:280]}{suffix}» (mensaje {tweet_id})")
    version_label = (
        "vigente" if version_id == item.topic_version_id else f"anterior {version_id[:8]}"
    )
    reference = f"Ronda {number}, tópico {path} («{topic.name}»), versión {version_label}."
    return "\n".join([reference, *(examples or ["No hay textos guardados para mostrar."])])
