"""Refinamiento de tópicos sobre los mensajes ya recuperados en monitoreo."""

from collections import defaultdict
from datetime import datetime

from foco_social.analysis_tools import TopicClusterer
from foco_social.config import Settings
from foco_social.llm import LLM
from foco_social.schemas import Topic, Tweet
from foco_social.sources.static import normalize

MAX_TOPIC_DEPTH = 3
MIN_TOPIC_MESSAGES = 12
MIN_SUBTOPIC_MESSAGES = 3


def eligible_topics(
    topics: list[Topic], assignments: list[dict[str, str]]
) -> dict[str, list[dict]]:
    leaves = {
        topic.path
        for topic in topics
        if topic.level < MAX_TOPIC_DEPTH and topic.n_tweets >= MIN_TOPIC_MESSAGES
    } - {topic.path.rpartition(".")[0] for topic in topics if "." in topic.path}
    groups = defaultdict(list)
    for row in assignments:
        if row.get("topic_path") in leaves and row.get("id") and row.get("text", "").strip():
            groups[row["topic_path"]].append(row)
    return {
        path: rows
        for path, rows in groups.items()
        if len({row["id"] for row in rows}) >= MIN_TOPIC_MESSAGES
        and len({normalize(row["text"]) for row in rows}) >= 2 * MIN_SUBTOPIC_MESSAGES
    }


def split_monitoring_topic(
    topics: list[Topic],
    assignments: list[dict[str, str]],
    *,
    path: str,
    theme: str,
    created_at: datetime,
    settings: Settings,
    llm: LLM,
) -> tuple[list[Topic], list[dict[str, str]]] | None:
    members = eligible_topics(topics, assignments).get(path)
    if members is None:
        return None
    parent = next(topic for topic in topics if topic.path == path)
    tweets = [
        Tweet(id=row["id"], text=row["text"], author="", created_at=created_at)
        for row in {row["id"]: row for row in members}.values()
    ]
    split = TopicClusterer(llm, settings).split(
        tweets,
        theme=theme,
        parent_path=parent.path,
        parent_name=parent.name,
        level=parent.level + 1,
        total_tweets=len(assignments),
        min_subtopic_messages=MIN_SUBTOPIC_MESSAGES,
    )
    if split is None:
        return None
    names = {topic.path: topic.name for topic in split.topics}
    paths = split.assignments
    return [*topics, *split.topics], [
        {**row, "topic_path": child_path, "subtopic": names[child_path]}
        if (child_path := paths.get(row.get("id", ""))) is not None
        else row
        for row in assignments
    ]
