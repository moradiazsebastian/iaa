"""Muestra breve de X que aporta vocabulario al primer plan."""

import re
from collections import Counter
from datetime import datetime, timedelta

from pydantic import BaseModel

from foco_social.config import Settings
from foco_social.sources.twitterapi import (
    LiveCoverage,
    SearchClause,
    TwitterApiSource,
    compile_search,
)

_RECENT = re.compile(
    r"\b(hoy|ayer|acaba de|reci[eé]n|reciente|esta (mañana|tarde|noche))\b", re.IGNORECASE
)
_PAST_DATE = re.compile(r"\b(?:19|20)\d{2}\b|\b\d{1,2}/\d{1,2}\b")
_ENTITY = re.compile(
    r"(?<!\w)[#@][\w]{2,30}\b|\b[A-ZÁÉÍÓÚÑ]{2,12}\b|\b[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+(?:[ -][A-ZÁÉÍÓÚÑ][a-záéíóúñü]+){1,3}\b"
)
_HASHTAG = re.compile(r"(?<!\w)#[\w]{3,40}\b")


class InitialExploration(BaseModel):
    coverage: LiveCoverage
    terms: list[str]
    references: list[str]


def exploration_clause(content: str) -> SearchClause | None:
    recent = _RECENT.search(content)
    if not recent or _PAST_DATE.search(content):
        return None
    text = _RECENT.sub(" ", content)
    text = re.sub(r"https?://\S+|\S+@\S+\.\S+", " ", text)
    for match in _ENTITY.finditer(text):
        terms = match[0].replace("-", " ").split()
        if all(len(term) <= 30 and term.upper() not in {"OR", "AND", "NOT"} for term in terms):
            return SearchClause(mode="all", terms=terms)
    return None


def explore_x(
    settings: Settings, clause: SearchClause, now: datetime, *, yesterday: bool
) -> InitialExploration:
    key = settings.twitterapi_io_api_key
    assert key is not None
    start = now - timedelta(hours=36 if yesterday else 8)
    plan = compile_search([], start, now, clauses=[clause], max_requests=1)
    plan.max_duration_seconds = 4
    source = TwitterApiSource(
        key.get_secret_value(),
        plan,
        min_request_interval=settings.twitterapi_io_min_request_interval_s,
        retry_transient=False,
    )
    posts = source.search([], limit=20)
    labels = Counter()
    for post in posts:
        labels.update(sorted({term.casefold() for term in _HASHTAG.findall(post.text)}))
    return InitialExploration(
        coverage=source.coverage,
        terms=[term for term, count in labels.most_common(8) if count >= 2],
        references=[
            f"https://x.com/i/web/status/{post.id}" for post in posts[:4] if post.id.isdigit()
        ],
    )
