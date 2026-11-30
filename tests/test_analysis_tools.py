from datetime import timedelta

import pytest

from foco_social.analysis_tools import TopicClusterer, search_tweets
from foco_social.llm import LLM
from foco_social.sources import ReplaySource, StaticSource


def test_search_tool_returns_hits_in_the_replayed_window_and_respects_limit(sample_csv):
    source = ReplaySource(sample_csv)
    source.advance(timedelta(days=30))
    keywords = ["INFLACIÓN", "sin-coincidencias"]
    result = search_tweets(source, keywords, until=source.now, limit=5)
    assert len({tweet.id for tweet in result.tweets}) == 5
    assert all(tweet.created_at <= source.now for tweet in result.tweets)
    assert result.hits == {"INFLACIÓN": 5, "sin-coincidencias": 0}

    empty = search_tweets(source, keywords, since=source.now + timedelta(days=1))
    assert empty.tweets == []
    assert empty.hits == dict.fromkeys(keywords, 0)


def test_cluster_tool_splits_only_the_supplied_tweets(settings, sample_csv):
    corpus = StaticSource(sample_csv).search(["debate", "encuesta", "voto"])
    subset = corpus[:24]
    tool = TopicClusterer(LLM(settings), settings)
    result = tool.split(
        subset, theme="elecciones", n_topics=2, parent_path="3", level=2, total_tweets=len(corpus)
    )
    assert result is not None
    assert set(result.assignments) == {tweet.id for tweet in subset}
    assert [topic.path for topic in result.topics] == ["3.1", "3.2"]
    assert all(topic.level == 2 for topic in result.topics)
    assert sum(topic.share_of_parent for topic in result.topics) == pytest.approx(1)
    assert sum(topic.share_of_total for topic in result.topics) == pytest.approx(
        len(subset) / len(corpus)
    )
    for topic in result.topics:
        assert all(
            result.assignments[tweet_id] == topic.path for tweet_id in topic.sample_tweet_ids
        )

    assert tool.split(subset[:2], theme="elecciones") is None
