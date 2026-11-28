"""Lectura de trazas: árbol para la terminal y resumen con totales.

La usan `foco trace` y, más adelante, el endpoint de la API.
"""

from collections import Counter, defaultdict
from typing import Any

KIND_MARK = {"run": "◆", "node": "■", "llm": "✦", "retrieval": "⌕", "clustering": "◎"}


def summarize_trace(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Totales de una corrida a partir de sus spans."""
    run = next((s for s in spans if s["kind"] == "run"), None)
    llm = [s for s in spans if s["kind"] == "llm"]
    events = [s for s in spans if s["kind"] == "event"]
    costs = [s["cost_usd"] for s in llm if not s["cache_hit"]]
    return {
        "run_id": spans[0]["run_id"] if spans else None,
        "status": _run_status(run),
        "duration_s": round(run["duration_ms"] / 1000, 2) if run else None,
        "spans": len(spans),
        "llm_calls": sum(not s["cache_hit"] for s in llm),
        "llm_cache_hits": sum(s["cache_hit"] for s in llm),
        "tokens_in": sum(s["tokens_in"] for s in llm),
        "tokens_out": sum(s["tokens_out"] for s in llm),
        "cost_usd": round(sum(c for c in costs if c is not None), 6),
        "cost_complete": all(c is not None for c in costs),
        "saved_cost_usd": round(
            sum(s["attributes"].get("saved_cost_usd") or 0 for s in llm if s["cache_hit"]), 6
        ),
        "events": dict(Counter(s["name"] for s in events)),
        "errors": [
            {"span": s["name"], "error": s["error"]} for s in spans if s["status"] == "error"
        ],
    }


def render_tree(spans: list[dict[str, Any]], kinds: set[str] | None = None) -> str:
    """Árbol de la corrida, un span por línea, con duración, tokens y costo.

    Con `kinds`, muestra solo esos tipos de span en una lista plana.
    """
    if kinds:
        selected = sorted((s for s in spans if s["kind"] in kinds), key=lambda s: s["started_at"])
        return "\n".join(_line(s) for s in selected)

    children: dict[str | None, list[dict]] = defaultdict(list)
    ids = {s["id"] for s in spans}
    for s in spans:
        parent = s["parent_id"] if s["parent_id"] in ids else None
        children[parent].append(s)
    for siblings in children.values():
        siblings.sort(key=lambda s: s["started_at"])

    lines: list[str] = []

    def walk(span: dict, prefix: str, last: bool, root: bool) -> None:
        connector = "" if root else ("└─ " if last else "├─ ")
        lines.append(prefix + connector + _line(span))
        kids = children.get(span["id"], [])
        next_prefix = prefix + ("" if root else ("   " if last else "│  "))
        for i, kid in enumerate(kids):
            walk(kid, next_prefix, i == len(kids) - 1, False)

    for root_span in children[None]:
        walk(root_span, "", True, True)
    return "\n".join(lines)


def render_summary(summary: dict[str, Any]) -> str:
    cost = f"USD {summary['cost_usd']:.4f}" + ("" if summary["cost_complete"] else " (incompleto)")
    lines = [
        f"Estado: {summary['status']} · {summary['duration_s']} s · {summary['spans']} spans",
        (
            f"LLM: {summary['llm_calls']} llamadas, {summary['llm_cache_hits']} desde caché · "
            f"{summary['tokens_in']:,} tokens de entrada, {summary['tokens_out']:,} de salida"
            f" · {cost}"
        ),
    ]
    if summary["saved_cost_usd"]:
        lines.append(f"Ahorro por caché: USD {summary['saved_cost_usd']:.4f}")
    if summary["events"]:
        lines.append("Eventos: " + ", ".join(f"{k} ×{v}" for k, v in summary["events"].items()))
    for err in summary["errors"]:
        lines.append(f"Error en {err['span']}: {err['error']}")
    return "\n".join(lines)


def _line(span: dict) -> str:
    if span["kind"] == "event":
        details = ", ".join(f"{k}={v}" for k, v in span["attributes"].items())
        return f"• {span['name']}" + (f" ({details})" if details else "")

    parts = [f"{KIND_MARK.get(span['kind'], '·')} {span['name']}", _duration(span["duration_ms"])]
    if span["kind"] == "llm":
        if span["cache_hit"]:
            parts.append("caché")
        else:
            parts.append(f"{span['tokens_in']:,}→{span['tokens_out']:,} tok")
            if span["cost_usd"] is not None:
                parts.append(f"USD {span['cost_usd']:.4f}")
    elif span["output"]:
        parts.append(", ".join(f"{k}={v}" for k, v in span["output"].items()))
    if span["status"] == "error":
        parts.append(f"✗ {span['error']}")
    return "  ".join(parts)


def _duration(ms: float) -> str:
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def _run_status(run: dict | None) -> str:
    if run is None:
        return "incompleta"  # la corrida se cortó antes de cerrar el span raíz
    if run["status"] == "error":
        return "failed"
    return run["attributes"].get("status", "succeeded")
