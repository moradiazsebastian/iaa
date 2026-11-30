"""Planes de análisis adicionales y su registro de ejecución."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from foco_social.tweet_analysis import Classifier


class SplitTopicRequest(BaseModel):
    kind: Literal["split_topic"]
    topic_path: Annotated[str, StringConstraints(pattern=r"^\d+(\.\d+)*$", max_length=50)]


class ReclassifyRequest(BaseModel):
    kind: Literal["reclassify"]
    classification: Classifier
    sentiment_target: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None


AnalysisRequest = Annotated[SplitTopicRequest | ReclassifyRequest, Field(discriminator="kind")]


class AnalysisProposal(BaseModel):
    id: str
    search_id: str
    result_version_id: str
    scope: AnalysisRequest
    reason: str
    messages: int
    models: dict[str, str]
    max_llm_calls: int
    max_cost_usd: float | None
    estimated_llm_cost_usd: float | None


class AnalysisExecution(BaseModel):
    proposal: AnalysisProposal
    status: Literal["completed", "unchanged", "rejected", "failed"]
    reason: str
    created_at: datetime
    trace: dict | None = None
    trace_spans: list[dict] = Field(default_factory=list)
