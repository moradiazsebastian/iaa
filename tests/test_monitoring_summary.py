import pytest

from foco_social.monitoring_summary import RoundEvidence, summarize_session
from foco_social.schemas import Topic
from foco_social.sources.twitterapi import LiveCoverage
from foco_social.tweet_analysis import TweetReview


def evidence(search_id, ids, relevant, label, cost, *, partial=False):
    return RoundEvidence(
        id=search_id,
        topics=[
            Topic(
                path="1",
                name=label,
                description="",
                level=1,
                n_tweets=len(ids),
                share_of_parent=1,
                share_of_total=1,
            )
        ],
        messages=[],
        reviews=[
            TweetReview(
                id=id_,
                text=f"Mensaje {id_}",
                mentions=[],
                hashtags=[],
                relevance="relevant" if id_ in relevant else "uncertain",
                relevance_source="rule",
                sentiment=None,
            )
            for id_ in ids
        ],
        coverage=None,
        live=LiveCoverage(
            queries=[],
            estimated_cost_usd=cost,
            partial=partial,
            reason="request_limit" if partial else "complete",
        ),
        trace={"cost_usd": 0.002, "llm_calls": 1, "cost_complete": True},
    )


def test_two_rounds_count_evidence_once_and_all_stages_once():
    first = evidence("first", ["1", "2"], {"1"}, "Debate", 0.003)
    second = evidence("second", ["1", "2", "3"], {"1", "2", "3"}, "Votación", 0.004, partial=True)
    summary = summarize_session(
        [first, second],
        [
            {"cost_usd": 0.001, "llm_calls": 1, "cost_complete": True},
            {"cost_usd": 0.002, "llm_calls": 1, "cost_complete": True},
        ],
        0.02,
    )
    assert (summary.unique_messages, summary.unique_relevant) == (3, 3)
    assert [(item.new_messages, item.new_relevant) for item in summary.rounds] == [(2, 1), (1, 2)]
    assert summary.rounds[1].new_topic_labels == ["Votación"]
    assert "solicitudes" in summary.rounds[1].coverage_gap
    assert summary.llm_calls == 4
    assert summary.known_total_usd == pytest.approx(0.014)
    assert summary.remaining_usd == pytest.approx(0.006)


def test_unpriced_usage_reports_known_subtotal_without_promising_remaining_balance():
    summary = summarize_session(
        [], [{"cost_usd": 0.002, "llm_calls": 2, "cost_complete": False}], 0.01
    )
    assert summary.known_total_usd == 0.002 and not summary.cost_complete
    assert summary.remaining_usd is None
