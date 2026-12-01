"""Arma el grafo de LangGraph.

    START -> plan_queries -> retrieve -> split_topic --(cola con pendientes)--> split_topic
                                                   \\--(cola vacía)----------> END

split_topic se repite hasta vaciar la cola: cada tópico generado por debajo de la
profundidad pedida se vuelve a encolar para buscar subtópicos.

Cada nodo corre dentro de un span de la traza (ver observability.py) que registra qué
claves del estado cambió.
"""

import functools
from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph

from foco_social.config import Settings
from foco_social.graph.nodes import Nodes
from foco_social.graph.state import AgentState
from foco_social.llm import LLM
from foco_social.observability import get_tracer
from foco_social.sources import TweetSource
from foco_social.topic_models import TopicFit


def _route(state: AgentState) -> str:
    return "split_topic" if state.get("queue") else END


def traced(name: str, node: Callable[[AgentState], dict]) -> Callable[[AgentState], dict]:
    """Envuelve un nodo en un span con el resumen de lo que cambió en el estado."""

    @functools.wraps(node)
    def wrapper(state: AgentState) -> dict:
        span_name, attributes = name, {"node": name}
        if name == "split_topic" and state.get("queue"):
            item = state["queue"][0]
            span_name = f"split_topic[{item['path'] or 'raíz'}]"
            attributes.update(
                path=item["path"], level=item["level"], n_tweets=len(item["tweet_ids"])
            )
        with get_tracer().span(span_name, "node", **attributes) as span:
            update = node(state)
            span.set_output(**describe_update(state, update or {}))
            return update

    return wrapper


def describe_update(state: AgentState, update: dict) -> dict[str, Any]:
    """Qué cambió en el estado, en conteos: nunca guarda mensajes ni listas enteras."""
    changes: dict[str, Any] = {}
    for key, new in update.items():
        old = state.get(key)
        if key == "keywords":
            changes[key] = ", ".join(new)
        elif key == "assignments":
            before = old or {}
            changes["assignments_changed"] = sum(before.get(k) != v for k, v in new.items())
        elif key == "topics":
            changes["topics_added"] = len(new) - len(old or [])
        elif key == "keyword_plan":
            changes["keyword_source"] = new.source
            if new.hits:
                changes["keywords_without_hits"] = sum(n == 0 for n in new.hits.values())
        elif isinstance(new, list | dict):
            changes[key] = f"{len(old or [])} → {len(new)}"
        else:
            changes[key] = new
    return changes


def build_graph(
    source: TweetSource, llm: LLM, settings: Settings, prepared_fit: TopicFit | None = None
):
    nodes = Nodes(source, llm, settings, prepared_fit=prepared_fit)
    graph = StateGraph(AgentState)
    graph.add_node("plan_queries", traced("plan_queries", nodes.plan_queries))
    graph.add_node("retrieve", traced("retrieve", nodes.retrieve))
    graph.add_node("split_topic", traced("split_topic", nodes.split_topic))

    graph.add_edge(START, "plan_queries")
    graph.add_edge("plan_queries", "retrieve")
    graph.add_conditional_edges("retrieve", _route, ["split_topic", END])
    graph.add_conditional_edges("split_topic", _route, ["split_topic", END])
    return graph.compile()
