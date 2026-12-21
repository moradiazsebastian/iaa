from datetime import datetime, timezone

import httpx
import pytest

from foco_social.sources import twitterapi

START = datetime(2023, 1, 1, tzinfo=timezone.utc)
END = datetime(2023, 1, 2, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    elapsed = 0.0

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr(twitterapi, "monotonic", lambda: elapsed)
    monkeypatch.setattr(twitterapi, "sleep", advance)
    monkeypatch.setattr(twitterapi, "_pacer", twitterapi.RequestPacer())
    return lambda: elapsed


def tweet(tweet_id):
    return {
        "id": str(tweet_id),
        "createdAt": "Sun Jan 01 15:00:00 +0000 2023",
        "text": "Debate presidencial y propuestas económicas",
        "author": {"userName": "example", "followers": 100},
        "likeCount": 4,
    }


def mock_provider(monkeypatch, *responses):
    requests = []
    client = httpx.Client

    def respond(request):
        requests.append(request)
        return responses[len(requests) - 1]

    monkeypatch.setattr(
        twitterapi.httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    return requests


def page(rows, cursor=None):
    return httpx.Response(
        200, json={"tweets": rows, "has_next_page": cursor is not None, "next_cursor": cursor}
    )


def test_compiles_bounded_queries_and_exposes_sampled_historical_windows():
    plan = twitterapi.compile_search(
        ["debate", 'texto" OR from:otro', *[str(i) + "x" * 99 for i in range(6)]],
        START,
        END.replace(month=3),
    )
    assert plan.sampled_windows and len(plan.queries) == 4
    assert all(len(query.query) <= 512 for query in plan.queries)
    assert all((query.until - query.since).days == 1 for query in plan.queries)
    assert '"texto OR from:otro"' in plan.queries[0].query
    assert plan.queries[0].since == START and plan.queries[-1].until == END.replace(month=3)


def test_compiles_combined_terms_and_exact_phrases_in_the_same_window():
    clause = twitterapi.SearchClause
    plan = twitterapi.compile_search(
        ["ignored"],
        START,
        END,
        clauses=[
            clause(mode="all", terms=["Rebord", "América"]),
            clause(mode="all", terms=["Rebord", "#Programa"]),
            clause(mode="phrase", terms=["Título del programa"]),
        ],
    )
    assert plan.queries[0].query.startswith(
        '((Rebord América) OR (Rebord #Programa) OR "Título del programa") since_time:'
    )
    with pytest.raises(ValueError, match="sin operadores"):
        twitterapi.compile_search(
            ["ignored"],
            START,
            END,
            clauses=[clause(mode="all", terms=["Rebord", "from:otro"])],
        )


def test_paginates_deduplicates_and_counts_billed_rows(monkeypatch):
    requests = mock_provider(
        monkeypatch, page([tweet(1), tweet(2)], "cursor-1"), page([tweet(2), tweet(3)])
    )
    plan = twitterapi.compile_search(["debate"], START, END)
    source = twitterapi.TwitterApiSource("local-test-key", plan)
    rows = source.search(["debate"], START, END)
    assert [row.id for row in rows] == ["1", "2", "3"]
    assert source.search(["debate"], START, END, 1) == rows[:1]
    assert len(requests) == 2
    assert requests[0].headers["X-API-Key"] == "local-test-key"
    assert requests[0].url.params["queryType"] == "Latest"
    assert "cursor" not in requests[0].url.params
    assert requests[1].url.params["cursor"] == "cursor-1"
    assert source.coverage.received == 4 and source.coverage.duplicates == 1
    assert not source.coverage.partial
    assert source.coverage.estimated_cost_usd == pytest.approx(0.0006)


def test_stops_when_a_new_cursor_returns_the_same_tweets(monkeypatch):
    requests = mock_provider(monkeypatch, page([tweet(1)], "new-1"), page([tweet(1)], "new-2"))
    source = twitterapi.TwitterApiSource("test", twitterapi.compile_search(["debate"], START, END))
    assert len(source.search(["debate"])) == 1
    assert len(requests) == 2
    assert source.coverage.partial and source.coverage.reason == "no_progress"


def test_retries_use_the_approved_request_budget(monkeypatch):
    requests = mock_provider(monkeypatch, httpx.Response(503), page([tweet(1)], "another"))
    plan = twitterapi.compile_search(["debate"], START, END).model_copy(update={"max_requests": 2})
    source = twitterapi.TwitterApiSource("test", plan)
    assert len(source.search(["debate"])) == 1
    assert len(requests) == 2 and source.coverage.reason == "request_limit"


def test_rate_limit_retry_keeps_cursor_and_honors_retry_after(monkeypatch, clock):
    requests = mock_provider(
        monkeypatch,
        page([tweet(1)], "next"),
        httpx.Response(429, headers={"Retry-After": "7"}),
        page([tweet(2)]),
    )
    source = twitterapi.TwitterApiSource("test", twitterapi.compile_search(["debate"], START, END))
    assert len(source.search(["debate"])) == 2
    assert [request.url.params.get("cursor") for request in requests] == [None, "next", "next"]
    assert clock() == pytest.approx(12.1)
    assert source.coverage.rate_limit_hits == 1
    assert source.coverage.retry_after_seconds is None and not source.coverage.partial


@pytest.mark.parametrize("retry_after, max_requests", [("60", 5), ("2", 2)])
def test_preserves_partial_tweets_when_retry_exceeds_budget(
    monkeypatch, clock, retry_after, max_requests
):
    requests = mock_provider(
        monkeypatch,
        page([tweet(1)], "next"),
        httpx.Response(429, headers={"Retry-After": retry_after}),
    )
    plan = twitterapi.compile_search(["debate"], START, END).model_copy(
        update={"max_requests": max_requests}
    )
    source = twitterapi.TwitterApiSource("test", plan)
    assert len(source.search(["debate"])) == 1
    assert len(requests) == 2 and clock() == pytest.approx(5.1)
    assert source.coverage.partial and source.coverage.provider_error == "HTTP 429"
    assert source.coverage.retry_after_seconds == max(6, int(retry_after))


def test_pacing_is_shared_for_consecutive_pilots(monkeypatch, clock):
    mock_provider(monkeypatch, page([tweet(1)]), page([tweet(2)]))
    plan = twitterapi.compile_search(["debate"], START, END)
    for _ in range(2):
        twitterapi.TwitterApiSource("test", plan, min_request_interval=0.1).search(["debate"])
    assert clock() == pytest.approx(0.1)


def test_credit_error_keeps_partial_results_and_does_not_retry(monkeypatch):
    requests = mock_provider(monkeypatch, page([tweet(1)], "next"), httpx.Response(402))
    source = twitterapi.TwitterApiSource("test", twitterapi.compile_search(["debate"], START, END))
    assert len(source.search(["debate"])) == 1
    assert len(requests) == 2
    assert source.coverage.partial and source.coverage.provider_error == "HTTP 402"


@pytest.mark.parametrize("row_count", [2, 3])
def test_distinguishes_complete_page_from_truncation_at_tweet_limit(monkeypatch, row_count):
    mock_provider(monkeypatch, page([tweet(i) for i in range(row_count)]))
    source = twitterapi.TwitterApiSource("test", twitterapi.compile_search(["debate"], START, END))
    assert len(source.search(["debate"], limit=2)) == 2
    assert source.coverage.partial is (row_count > 2)
    assert source.coverage.received == row_count


def test_rejects_out_of_window_rows_and_counts_empty_page_minimum(monkeypatch):
    outside = {**tweet(2), "createdAt": END.isoformat()}
    mock_provider(monkeypatch, page([outside], "next"), page([]))
    source = twitterapi.TwitterApiSource("test", twitterapi.compile_search(["debate"], START, END))
    assert source.search(["debate"]) == []
    assert source.coverage.partial and source.coverage.invalid == 1
    assert source.coverage.estimated_cost_usd == pytest.approx(0.0003)


@pytest.mark.parametrize("messages, request_budget", [(240, 12), (2000, 100)])
def test_large_approved_downloads_cross_previous_caps(monkeypatch, clock, messages, request_budget):
    requests = mock_provider(
        monkeypatch,
        *[
            page(
                [tweet(i) for i in range(start, start + 20)],
                str(start + 20) if start + 20 < messages else None,
            )
            for start in range(0, messages, 20)
        ],
    )
    plan = twitterapi.compile_search(["debate"], START, END, max_requests=request_budget)
    source = twitterapi.TwitterApiSource("test", plan)
    assert len(source.search(["debate"], limit=messages)) == messages
    assert len(requests) == request_budget
    assert clock() > 30
    assert source.coverage.reason == "complete" and not source.coverage.partial
    assert source.coverage.estimated_cost_usd <= plan.max_cost_usd


def test_expanded_download_still_enforces_message_and_request_caps(monkeypatch):
    with pytest.raises(ValueError, match="1 y 100"):
        twitterapi.compile_search(["debate"], START, END, max_requests=101)
    requests = mock_provider(
        monkeypatch,
        *[
            page([tweet(i) for i in range(start, start + 20)], str(start + 20))
            for start in range(0, 2000, 20)
        ],
    )
    source = twitterapi.TwitterApiSource(
        "test", twitterapi.compile_search(["debate"], START, END, max_requests=100)
    )
    assert len(source.search(["debate"], limit=2100)) == 2000
    assert len(requests) == 100
    assert source.coverage.partial and source.coverage.reason == "tweet_limit"


def test_saved_plan_exposes_current_editable_ceiling_without_expanding_approved_scope():
    saved = twitterapi.compile_search(["debate"], START, END).model_dump(mode="json")
    saved.update(max_request_limit=10, max_requests=5, max_duration_seconds=30)
    restored = twitterapi.LiveSearchPlan.model_validate(saved).model_dump(mode="json")
    assert restored["max_request_limit"] == 100
    assert restored["max_requests"] == 5
    assert restored["max_duration_seconds"] == 30
    assert restored["max_cost_usd"] == saved["max_cost_usd"]


@pytest.mark.parametrize(
    "payload, stopped",
    [({"code": "service_discontinued"}, True), ({"code": "gone"}, False), ([], False)],
)
def test_discontinued_search_stops_pending_windows_and_pages(monkeypatch, payload, stopped):
    requests = mock_provider(
        monkeypatch,
        page([tweet(1)], "next"),
        httpx.Response(410, json=payload),
        page([{**tweet(2), "createdAt": "2023-03-01T15:00:00Z"}]),
        page([tweet(3)]),
    )
    plan = twitterapi.compile_search(["debate"], START, END.replace(month=3))
    source = twitterapi.TwitterApiSource("test", plan)
    rows = source.search(["debate"])
    assert len(requests) == (2 if stopped else 4)
    assert [row.id for row in rows] == (["1"] if stopped else ["1", "2", "3"])
    assert source.coverage.partial and source.coverage.reason == "provider_error"
    assert source.coverage.estimated_cost_usd == pytest.approx(len(rows) * twitterapi.PRICE_PER_ROW)
