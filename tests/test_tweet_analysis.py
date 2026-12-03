import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from foco_social import decisions
from foco_social.observability import MemorySink, Tracer, use_tracer
from foco_social.schemas import Tweet
from foco_social.tweet_analysis import Assessment, BatchAssessment, ReviewedSource, TweetReview


def make_tweet(tweet_id, text):
    return Tweet(id=tweet_id, text=text, author="autor", created_at=datetime.now(timezone.utc))


class Source:
    def __init__(self, tweets):
        self.tweets = tweets

    def search(self, keywords, since=None, until=None, limit=1000):
        return self.tweets[:limit]


def review_source(tweets, llm=None, mode="local", target=None):
    return ReviewedSource(
        Source(tweets),
        llm,
        theme="elecciones",
        situation="Propuestas de candidatos",
        mode=mode,
        sentiment_target=target,
        provider="openai",
        key=None,
    )


def test_local_relevance_preserves_doubtful_messages_and_deduplicates():
    strong = make_tweet("a", "Propuestas económicas de @Candidata #Elecciones @candidata")
    vague = make_tweet("b", "La asistencia al debate fue alta")
    links = make_tweet("c", "https://example.test/debate")
    source = review_source([strong, vague, links, strong])
    assert [t.id for t in source.search(["propuestas económicas", "debate"])] == ["a", "b"]
    assert source.coverage.duplicates == 1
    assert source.coverage.retrieved_by_keyword == {"propuestas económicas": 1, "debate": 2}
    assert source.coverage.included_by_keyword == {"propuestas económicas": 1, "debate": 1}
    assert source.coverage.relevance == {"relevant": 1, "uncertain": 1, "irrelevant": 1}
    assert source.reviews[0].mentions == ["@candidata"]
    assert source.reviews[0].hashtags == ["#elecciones"]
    assert source.reviews[1].sentiment is None


def test_structured_classification_filters_and_records_sentiment():
    class Classifier:
        def structured(self, schema, system, evidence, *, task):
            assert task == "classify_tweets"
            assert json.loads(evidence)["sentiment_target"] == "propuestas"
            return BatchAssessment(
                tweets=[
                    Assessment(index=1, relevance="irrelevant", sentiment="uncertain"),
                    Assessment(index=0, relevance="relevant", sentiment="negative"),
                ]
            )

    tweets = [
        make_tweet("a", "No me convencen las propuestas"),
        make_tweet("b", "debate futbolero"),
    ]
    source = review_source(tweets, Classifier(), "structured", "propuestas")
    assert [tweet.id for tweet in source.search(["debate", "propuestas"])] == ["a"]
    assert source.reviews[0].sentiment == "negative"
    assert source.reviews[1].relevance_source == "model"
    assert source.coverage.classified_by_model == 2


def test_invalid_batch_preserves_messages_and_bounded_calls():
    calls = []

    def structured(schema, system, evidence, **kwargs):
        calls.append(len(json.loads(evidence)["tweets"]))
        return BatchAssessment(
            tweets=[Assessment(index=0, relevance="irrelevant", sentiment="uncertain")] * calls[-1]
        )

    tweets = [make_tweet(str(i), "Debate") for i in range(120)]
    source = review_source(tweets, SimpleNamespace(structured=structured), "structured")
    sink = MemorySink()
    tracer = Tracer("bad-batch", sink)
    with use_tracer(tracer):
        assert source.search(["debate"]) == tweets
    assert calls == [20, 20, 20, 20, 20, 20]
    assert tracer.degraded
    assert all(review.relevance == "uncertain" for review in source.reviews)


def test_reuses_model_review_when_tweet_content_matches():
    def structured(schema, system, evidence, **kwargs):
        assert json.loads(evidence)["tweets"] == {"0": "Una reacción nueva al debate"}
        return BatchAssessment(
            tweets=[Assessment(index=0, relevance="relevant", sentiment="uncertain")]
        )

    old = make_tweet("old", "Una reacción sobre otro debate")
    new = make_tweet("new", "Una reacción nueva al debate")
    source = review_source([old, new], SimpleNamespace(structured=structured), "structured")
    source.previous_reviews = {
        old.id: TweetReview(
            id=old.id,
            text=old.text,
            mentions=[],
            hashtags=[],
            relevance="irrelevant",
            relevance_source="model",
            sentiment=None,
        ),
    }
    assert source.search(["debate"]) == [new]
    assert [review.relevance for review in source.reviews] == ["irrelevant", "relevant"]


def test_classifies_large_corpus_in_small_batches_and_keeps_excess_messages():
    batches = []

    def structured(schema, system, evidence, **kwargs):
        messages = json.loads(evidence)["tweets"]
        batches.append(len(messages))
        return BatchAssessment(
            tweets=[
                Assessment(index=int(index), relevance="relevant", sentiment="neutral")
                for index in messages
            ]
        )

    tweets = [make_tweet(str(i), "Debate") for i in range(2025)]
    source = review_source(tweets, SimpleNamespace(structured=structured), "structured")
    assert source.search(["debate"], limit=2025) == tweets
    assert batches == [20] * 100
    assert source.coverage.classified_by_model == 2000
    assert source.coverage.relevance == {"relevant": 2000, "uncertain": 25, "irrelevant": 0}


@pytest.mark.parametrize("provider", ["openai", "google_genai"])
def test_native_decisions_use_official_contract_and_track_usage(monkeypatch, provider):
    def post(url, *, headers, timeout, json):
        assert url == decisions.ENDPOINTS[provider]
        assert json["model"] == decisions.DECISION_MODELS[provider]
        assert json["input"] == "El debate"
        if provider == "openai":
            assert headers == {"Authorization": "Bearer fake"}
            assert json["questions"] == [
                {
                    "name": "r0",
                    "type": "choice",
                    "instructions": "¿Relevante?",
                    "choices": [{"value": "y", "description": "Sí"}],
                }
            ]
            response = {"usage": {"input_tokens": 100}, "answers": [{"name": "r0", "choice": "y"}]}
        else:
            assert headers == {"x-goog-api-key": "fake"}
            assert json["questions"] == {
                "r0": {"type": "choice", "instructions": "¿Relevante?", "criteria": {"y": "Sí"}}
            }
            response = {"usage": {"total_input_tokens": 100}, "answers": {"r0": {"choice": "y"}}}
        return httpx.Response(200, json=response, request=httpx.Request("POST", url))

    monkeypatch.setattr(decisions.httpx, "post", post)
    sink = MemorySink()
    tracer = Tracer("classifier", sink)
    with use_tracer(tracer):
        assert decisions.decide(
            provider, "fake", "El debate", {"r0": ("¿Relevante?", {"y": "Sí"})}
        ) == {"r0": "y"}
    assert tracer.total_tokens_in == 100
    assert tracer.total_cost_usd == pytest.approx(0.00001)
    assert sink.spans[-1]["attributes"]["endpoint"] == "decisions"
