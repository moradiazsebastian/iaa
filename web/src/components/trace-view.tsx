"use client";

import useSWR from "swr";
import { Boxes, CircleAlert, CircleDot, Flag, Play, Search, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { fetchTrace, historyErrorMessage } from "@/lib/api";
import { formatMs, formatNumber, formatUsd, statusLabels } from "@/lib/format";
import type { SpanKind, Trace, TraceSpan, TraceSummary } from "@/lib/types";

const KIND: Record<SpanKind, { icon: ReactNode; label: string }> = {
  run: { icon: <Play aria-hidden="true" />, label: "Corrida" },
  node: { icon: <CircleDot aria-hidden="true" />, label: "Paso del agente" },
  llm: { icon: <Sparkles aria-hidden="true" />, label: "Llamada al LLM" },
  retrieval: { icon: <Search aria-hidden="true" />, label: "Búsqueda" },
  clustering: { icon: <Boxes aria-hidden="true" />, label: "Agrupamiento" },
  event: { icon: <Flag aria-hidden="true" />, label: "Evento" },
};

const EVENT_LABELS: Record<string, string> = {
  max_llm_reassign_reached: "Tope de mensajes revisados por el LLM",
  recursion_limit_reached: "Límite de pasos del agente",
  budget_exceeded: "Presupuesto agotado",
  degraded: "Paso hecho sin LLM",
  not_split: "Tema sin subdividir",
};

const tracePath = (runId: string) => `/api/runs/${encodeURIComponent(runId)}/trace`;
const isFinished = (trace?: Trace) => !!trace && trace.summary.status !== "incompleta";

/** Ejecución paso a paso de una corrida. Se actualiza sola mientras la corrida sigue. */
export function TraceView({ runId, active }: { runId: string; active?: boolean }) {
  const { data, error, isLoading } = useSWR(tracePath(runId), fetchTrace, {
    refreshInterval: (latest) => (active === false || isFinished(latest) ? 0 : 2000),
    revalidateOnFocus: false,
  });

  if (error) return <div className="inline-empty">{historyErrorMessage(error)}</div>;
  if (isLoading || !data) return <div className="inline-empty">Cargando la ejecución…</div>;
  return <TraceTimeline summary={data.summary} spans={data.spans} />;
}

export function TraceTimeline({ summary, spans, labels }: {
  summary: Omit<TraceSummary, "status" | "errors"> & { status: string; errors?: TraceSummary["errors"] };
  spans: TraceSpan[];
  labels?: Record<string, string>;
}) {
  if (!spans.length) return <div className="inline-empty">La corrida todavía no registró pasos.</div>;

  const rows = flattenTree(spans);
  const t0 = Math.min(...spans.map((s) => Date.parse(s.started_at)));
  const tEnd = Math.max(...spans.map((s) => Date.parse(s.ended_at)));
  const total = Math.max(tEnd - t0, 1);

  return (
    <section className="trace-view" aria-label="Ejecución paso a paso">
      <div className="trace-summary">
        <SummaryItem label="Estado" value={labels?.[summary.status] ?? statusLabels[summary.status] ?? summary.status} tone={summary.status} />
        <SummaryItem label="Duración" value={summary.duration_s === null ? "en curso" : formatMs(summary.duration_s * 1000)} />
        <SummaryItem label="Pasos" value={formatNumber(summary.spans)} />
        <SummaryItem
          label="Llamadas al LLM"
          value={`${formatNumber(summary.llm_calls)}${summary.llm_cache_hits ? ` + ${formatNumber(summary.llm_cache_hits)} caché` : ""}`}
        />
        <SummaryItem label="Tokens" value={`${formatNumber(summary.tokens_in)} → ${formatNumber(summary.tokens_out)}`} />
        <SummaryItem
          label="Costo"
          value={`${formatUsd(summary.cost_usd)}${summary.cost_complete ? "" : " *"}`}
          hint={summary.cost_complete ? undefined : "Hay un modelo sin precio cargado: el costo está incompleto"}
        />
      </div>

      {Object.keys(summary.events).length > 0 && (
        <div className="trace-events">
          {Object.entries(summary.events).map(([name, count]) => (
            <span className="keyword-pill" key={name}>{EVENT_LABELS[name] ?? name} × {count}</span>
          ))}
        </div>
      )}
      {summary.errors?.map((e) => (
        <div className="run-alert trace-error" role="alert" key={e.span}>
          <CircleAlert aria-hidden="true" />
          <span><strong>{e.span}</strong>: {e.error}</span>
        </div>
      ))}

      <ol className="trace-rows">
        {rows.map(({ span, depth }) => (
          <TraceRow key={span.id} span={span} label={labels?.[span.name]} depth={depth} t0={t0} total={total} />
        ))}
      </ol>
      <p className="metrics-footnote">
        Cada barra muestra cuándo empezó y cuánto duró el paso dentro de la corrida.
        {spans.some((span) => spanDetails(span).length > 0) && " Abrí un paso para ver su detalle."}
      </p>
    </section>
  );
}

/** Últimos pasos terminados de una corrida en curso (se consulta cada 1,5 s). */
export function LiveSteps({ runId }: { runId: string }) {
  const { data } = useSWR(tracePath(runId), fetchTrace, {
    refreshInterval: 1500,
    shouldRetryOnError: false, // los primeros pedidos pueden llegar antes de que exista la corrida
    revalidateOnFocus: false,
  });
  const steps = (data?.spans ?? []).filter((s) => s.kind !== "run" && s.kind !== "event");
  if (!steps.length) return null;
  const recent = steps.slice(-4);

  return (
    <div className="live-steps" aria-live="polite">
      <span className="rail-label">{formatNumber(steps.length)} PASOS TERMINADOS</span>
      <ul>
        {recent.map((s) => (
          <li key={s.id}>
            <span className="trace-kind">{KIND[s.kind].icon}</span>
            <span className="live-step-name">{s.name}</span>
            <span className="live-step-time">{formatMs(s.duration_ms)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// --- Filas ----------------------------------------------------------------------

function TraceRow({ span, label, depth, t0, total }: { span: TraceSpan; label?: string; depth: number; t0: number; total: number }) {
  const offset = ((Date.parse(span.started_at) - t0) / total) * 100;
  const width = Math.max((span.duration_ms / total) * 100, 0.6);
  const details = spanDetails(span);
  const isEvent = span.kind === "event";

  const header = (
    <div className={`trace-row kind-${span.kind}${span.status === "error" ? " is-error" : ""}`}>
      <div className="trace-label" style={{ paddingLeft: `min(${depth * 16}px, var(--trace-indent-limit, 96px))` }}>
        <span className="trace-kind" title={KIND[span.kind].label}>{KIND[span.kind].icon}</span>
        <span className="trace-name">{label ?? (isEvent ? EVENT_LABELS[span.name] ?? span.name : span.name)}</span>
        {span.cache_hit && <span className="trace-badge">caché</span>}
        {span.status === "error" && <span className="trace-badge is-error">error</span>}
      </div>
      <div className="trace-bar-track" aria-hidden="true">
        {isEvent ? (
          <span className="trace-tick" style={{ left: `${offset}%` }} />
        ) : (
          <span className="trace-bar" style={{ left: `${Math.min(offset, 99.4)}%`, width: `${Math.min(width, 100 - offset)}%` }} />
        )}
      </div>
      <div className="trace-metrics">
        {!isEvent && <span>{formatMs(span.duration_ms)}</span>}
        {span.kind === "llm" && !span.cache_hit && (
          <span>{formatNumber(span.tokens_in)}→{formatNumber(span.tokens_out)} tok · {formatUsd(span.cost_usd)}</span>
        )}
      </div>
    </div>
  );

  return (
    <li>
      {details.length ? (
        <details className="trace-details">
          <summary>{header}</summary>
          <dl className="trace-detail-list">
            {details.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </details>
      ) : (
        header
      )}
    </li>
  );
}

function spanDetails(span: TraceSpan): [string, string][] {
  const items: [string, string][] = [];
  const add = (prefix: string, values: Record<string, unknown>) => {
    for (const [key, value] of Object.entries(values)) {
      if (value === null || value === undefined || value === "") continue;
      items.push([`${prefix}${key}`, typeof value === "string" ? value : JSON.stringify(value)]);
    }
  };
  if (span.error) items.push(["error", span.error]);
  add("", span.attributes);
  add("entrada · ", span.input);
  add("salida · ", span.output);
  return items;
}

function SummaryItem({ label, value, tone, hint }: { label: string; value: string; tone?: string; hint?: string }) {
  return (
    <div className={`trace-summary-item${tone ? ` tone-${tone}` : ""}`} title={hint}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

/** Árbol de spans en orden de ejecución, con la profundidad de cada uno. */
function flattenTree(spans: TraceSpan[]): { span: TraceSpan; depth: number }[] {
  const ids = new Set(spans.map((s) => s.id));
  const children = new Map<string | null, TraceSpan[]>();
  for (const span of spans) {
    const parent = span.parent_id && ids.has(span.parent_id) ? span.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), span]);
  }
  for (const list of children.values()) {
    list.sort((a, b) => a.started_at.localeCompare(b.started_at) || (a.kind === "run" ? -1 : 0));
  }
  const rows: { span: TraceSpan; depth: number }[] = [];
  const walk = (parent: string | null, depth: number) => {
    for (const span of children.get(parent) ?? []) {
      rows.push({ span, depth });
      walk(span.id, depth + 1);
    }
  };
  walk(null, 0);
  return rows;
}
