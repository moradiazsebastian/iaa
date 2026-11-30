"""Búsqueda paginada en X con consultas y límites fijados en la propuesta."""

import re
from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from threading import Lock
from time import monotonic, sleep
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from foco_social.config import DEFAULT_TWITTERAPI_REQUEST_INTERVAL_S
from foco_social.schemas import Tweet

ENDPOINT = "https://api.twitterapi.io/twitter/tweet/advanced_search"
MAX_LIVE_TWEETS = 80
MAX_REQUESTS = 5
MAX_PAGE_ROWS = 20
DOWNLOAD_TIME_BUDGET = 30
PRICE_PER_ROW = 0.00015
RECENT_WINDOW = timedelta(days=7)
TRANSIENT_STATUS = {500, 502, 503, 504}
QueryStatus = Literal["pending", "finished", "no_progress", "provider_error"]


class LiveQuery(BaseModel):
    query: str
    since: datetime
    until: datetime


class LiveSearchPlan(BaseModel):
    queries: list[LiveQuery] = Field(min_length=1, max_length=MAX_REQUESTS)
    max_requests: int = Field(MAX_REQUESTS, ge=1, le=MAX_REQUESTS)
    max_cost_usd: float = round(MAX_REQUESTS * MAX_PAGE_ROWS * PRICE_PER_ROW, 6)
    sampled_windows: bool = False
    max_duration_seconds: int = DOWNLOAD_TIME_BUDGET


class QueryCoverage(BaseModel):
    query: LiveQuery
    status: QueryStatus = "pending"
    requests: int = 0
    received: int = 0


class LiveCoverage(BaseModel):
    queries: list[QueryCoverage]
    requests: int = 0
    received: int = 0
    duplicates: int = 0
    invalid: int = 0
    unique: int = 0
    estimated_cost_usd: float = 0
    partial: bool = True
    reason: Literal[
        "complete", "tweet_limit", "request_limit", "time_limit", "provider_error", "no_progress"
    ] = "complete"
    provider_error: str | None = None
    rate_limit_hits: int = 0
    retry_after_seconds: int | None = None


class RequestPacer:
    def __init__(self):
        self._lock = Lock()
        self._next_request = 0.0

    def wait(self, deadline: float, interval: float) -> bool:
        while True:
            with self._lock:
                now = monotonic()
                if max(now, self._next_request) >= deadline:
                    return False
                delay = self._next_request - now
                if delay <= 0:
                    self._next_request = now + interval
                    return True
            sleep(delay)

    def defer(self, delay: float) -> None:
        with self._lock:
            self._next_request = max(self._next_request, monotonic() + delay)


_pacer = RequestPacer()


def _retry_delay(header: str | None, interval: float) -> float:
    if header:
        try:
            return max(interval, int(header))
        except ValueError:
            try:
                at = parsedate_to_datetime(header)
                if at.tzinfo is not None:
                    return max(interval, (at - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, OverflowError):
                pass
    return max(interval, DEFAULT_TWITTERAPI_REQUEST_INTERVAL_S)


def compile_search(keywords: list[str], since: datetime, until: datetime) -> LiveSearchPlan:
    since = since.astimezone(timezone.utc).replace(microsecond=0)
    until = until.astimezone(timezone.utc).replace(microsecond=0)
    start, end = int(since.timestamp()), int(until.timestamp())
    if end <= start:
        raise ValueError("La búsqueda en vivo necesita un período de al menos un segundo.")
    suffix = f" since_time:{start} until_time:{end}"
    terms = list(
        dict.fromkeys(
            f'"{term}"'
            for keyword in keywords
            if (term := " ".join(re.sub(r'["\\]', " ", keyword).split()))
        )
    )
    if not terms:
        raise ValueError("Ingresá al menos un término de búsqueda válido.")
    groups: list[str] = []
    current: list[str] = []
    for term in terms:
        if len(f"({' OR '.join([*current, term])}){suffix}") > 512:
            groups.append(" OR ".join(current))
            current = []
        current.append(term)
    groups.append(" OR ".join(current))
    if len(groups) > MAX_REQUESTS:
        raise ValueError("Reducí los términos para respetar el máximo de consultas.")
    windows = [(since, until)]
    sampled = until - since > RECENT_WINDOW
    if sampled:
        # Spread the budget over the selected period so an old interval does not
        # silently turn into a sample from just its latest day.
        count = min(MAX_REQUESTS // len(groups), 3)
        step = (until - since - timedelta(days=1)) / max(1, count - 1)
        first = since + (until - since - timedelta(days=1)) / 2 if count == 1 else since
        windows = [(first + step * i, first + step * i + timedelta(days=1)) for i in range(count)]
    queries = [
        LiveQuery(
            query=f"({group}) since_time:{int(left.timestamp())} until_time:{int(right.timestamp())}",
            since=left,
            until=right,
        )
        for left, right in windows
        for group in groups
    ]
    return LiveSearchPlan(queries=queries, sampled_windows=sampled)


class TwitterApiSource:
    def __init__(
        self,
        key: str,
        plan: LiveSearchPlan,
        *,
        min_request_interval: float = DEFAULT_TWITTERAPI_REQUEST_INTERVAL_S,
    ):
        self.key = key
        self.plan = plan
        self.min_request_interval = min_request_interval
        self.coverage = LiveCoverage(queries=[QueryCoverage(query=query) for query in plan.queries])
        self._tweets: list[Tweet] | None = None

    def search(
        self,
        keywords: list[str],
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = MAX_LIVE_TWEETS,
    ) -> list[Tweet]:
        if self._tweets is not None:
            return self._tweets[:limit]
        limit = min(limit, MAX_LIVE_TWEETS)
        coverage = self.coverage
        pending = deque((i, "", False) for i in range(len(coverage.queries)))
        cursors: list[set[str]] = [set() for _ in coverage.queries]
        observed: list[set[str]] = [set() for _ in coverage.queries]
        tweets: dict[str, Tweet] = {}
        charged_rows = 0
        truncated = False
        deadline = monotonic() + self.plan.max_duration_seconds
        rate_limited_query: int | None = None
        with httpx.Client(headers={"X-API-Key": self.key}) as client:
            while pending and coverage.requests < self.plan.max_requests and len(tweets) < limit:
                if not _pacer.wait(deadline, self.min_request_interval):
                    break
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                i, cursor, retried = pending.popleft()
                window = coverage.queries[i]
                params = {"query": window.query.query, "queryType": "Latest"}
                if cursor:
                    params["cursor"] = cursor
                coverage.requests += 1
                window.requests += 1
                try:
                    response = client.get(ENDPOINT, params=params, timeout=min(4.0, remaining))
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    if status == 429:
                        delay = _retry_delay(
                            exc.response.headers.get("Retry-After"), self.min_request_interval
                        )
                        _pacer.defer(delay)
                        coverage.rate_limit_hits += 1
                        coverage.retry_after_seconds = ceil(delay)
                        rate_limited_query = i
                        if not retried:
                            pending.appendleft((i, cursor, True))
                            continue
                        break
                    if status in TRANSIENT_STATUS and not retried:
                        pending.append((i, cursor, True))
                        continue
                    window.status = "provider_error"
                    coverage.provider_error = f"HTTP {status}"
                    if status in {401, 402, 403}:
                        break
                    continue
                except httpx.RequestError:
                    if not retried:
                        pending.append((i, cursor, True))
                        continue
                    window.status = "provider_error"
                    coverage.provider_error = "Error de conexión"
                    continue
                if rate_limited_query == i:
                    rate_limited_query = None
                    coverage.retry_after_seconds = None
                try:
                    payload = response.json()
                    rows = payload["tweets"]
                    if not isinstance(rows, list) or not isinstance(payload["has_next_page"], bool):
                        raise TypeError("Respuesta inválida")
                except (KeyError, TypeError, ValueError):
                    charged_rows += 1
                    window.status = "provider_error"
                    coverage.provider_error = "Respuesta inválida"
                    continue
                charged_rows += max(1, len(rows))
                coverage.received += len(rows)
                window.received += len(rows)
                fresh_ids = set()
                for row in rows:
                    try:
                        tweet = _to_tweet(row)
                        if not window.query.since <= tweet.created_at < window.query.until:
                            raise ValueError("Fuera de la ventana aprobada")
                    except (AttributeError, KeyError, TypeError, ValueError):
                        coverage.invalid += 1
                        continue
                    fresh_ids.add(tweet.id)
                    if tweet.id in tweets:
                        coverage.duplicates += 1
                    elif len(tweets) < limit:
                        tweets[tweet.id] = tweet
                    else:
                        truncated = True
                if not payload["has_next_page"]:
                    window.status = "finished"
                    continue
                next_cursor = payload.get("next_cursor")
                if (
                    not isinstance(next_cursor, str)
                    or not next_cursor
                    or next_cursor in cursors[i]
                    or (cursor and rows and not fresh_ids - observed[i])
                ):
                    window.status = "no_progress"
                    continue
                observed[i].update(fresh_ids)
                cursors[i].add(next_cursor)
                pending.append((i, next_cursor, False))
        if rate_limited_query is not None and not coverage.provider_error:
            coverage.queries[rate_limited_query].status = "provider_error"
            coverage.provider_error = "HTTP 429"
        coverage.unique = len(tweets)
        coverage.estimated_cost_usd = round(charged_rows * PRICE_PER_ROW, 6)
        if len(tweets) >= limit and (pending or truncated):
            coverage.reason = "tweet_limit"
        elif coverage.provider_error:
            coverage.reason = "provider_error"
        elif pending and coverage.requests >= self.plan.max_requests:
            coverage.reason = "request_limit"
        elif pending:
            coverage.reason = "time_limit"
        elif any(window.status == "no_progress" for window in coverage.queries):
            coverage.reason = "no_progress"
        coverage.partial = (
            coverage.reason != "complete" or self.plan.sampled_windows or coverage.invalid > 0
        )
        self._tweets = list(tweets.values())
        return self._tweets


def _to_tweet(row: dict) -> Tweet:
    author = row.get("author") or {}
    at = row["createdAt"]
    try:
        at = datetime.fromisoformat(at)
    except ValueError:
        at = parsedate_to_datetime(at)
    if at.tzinfo is None:
        raise ValueError("El tweet no tiene zona horaria.")
    return Tweet(
        id=row["id"],
        text=row["text"],
        created_at=at,
        author=author.get("userName") or "",
        author_followers=author.get("followers") or 0,
        likes=row.get("likeCount") or 0,
        retweets=row.get("retweetCount") or 0,
    )
