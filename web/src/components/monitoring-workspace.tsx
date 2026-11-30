"use client";

import { useId, useRef, useState, useTransition, type FormEvent } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowRight, CircleAlert, Plus } from "lucide-react";
import { AssignmentTable } from "@/components/assignment-table";
import { MonitoringProposal } from "@/components/monitoring-proposal";
import { TopicTree } from "@/components/topic-tree";
import { ApiError, fetchAnalysisOptions, historyErrorMessage, requestJson } from "@/lib/api";
import { formatNumber, formatSeconds, formatUsd } from "@/lib/format";
import { splitKeywords, validKeywords } from "@/lib/monitoring-input";
import {
  createSession, proposeNextSearch, resolveProposal, sendSituation, sessionPath,
  type LiveCoverage, type MonitoringSession, type PilotResult, type TweetSource,
} from "@/lib/monitoring";

function monitoringError(error: unknown) {
  if (error instanceof ApiError && error.status === 422) return "Revisá los datos ingresados.";
  return historyErrorMessage(error);
}

function Alert({ message }: { message: string }) {
  return <p className="run-alert" role="alert"><CircleAlert aria-hidden="true" />{message}</p>;
}

export function StartMonitoring() {
  const { bfcacheId } = useRouter();
  return <NewMonitoringSession key={bfcacheId} />;
}

function NewMonitoringSession() {
  const router = useRouter();
  const { data: options, error: optionsError, mutate } = useSWR("/api/options", fetchAnalysisOptions, {
    shouldRetryOnError: false,
  });
  const [choice, setChoice] = useState<boolean | null>(null);
  const [source, setSource] = useState<TweetSource>("dataset");
  const [submitting, setSubmitting] = useState(false);
  const [navigating, startNavigation] = useTransition();
  const [error, setError] = useState("");
  const [resumeSession, setResumeSession] = useState<string | null>(null);
  const locked = useRef(false);
  const busy = submitting || navigating;
  const useLlm = Boolean(options?.llm_available && (choice ?? true));

  async function start(content: string, keywords: string[] | null) {
    if (locked.current || navigating) return;
    locked.current = true;
    setSubmitting(true);
    setError("");
    let session: MonitoringSession | null = null;
    try {
      session = await createSession(useLlm, source);
      await sendSituation(session.id, content, keywords);
      const destination = `/monitoreo/${encodeURIComponent(session.id)}`;
      startNavigation(() => router.push(destination));
    } catch (error) {
      setError(monitoringError(error));
      setResumeSession(session?.id ?? null);
    } finally {
      setSubmitting(false);
      locked.current = false;
    }
  }

  return (
    <div className="monitor-workspace">
      <header className="monitor-heading">
        <div>
          <h1>Chat de monitoreo</h1>
          <p>Contá qué situación querés entender y revisá el plan antes de ejecutar la búsqueda.</p>
        </div>
      </header>
      <section className="config-card monitor-thread" aria-label="Nueva conversación">
        {options?.live_search_available && (
          <div className="field-block">
            <label htmlFor="monitor-source">Fuente</label>
            <select id="monitor-source" value={source} disabled={busy}
              onChange={(event) => setSource(event.target.value as TweetSource)}>
              <option value="dataset">Dataset local</option>
              <option value="twitterapi">Búsqueda en vivo en X</option>
            </select>
          </div>
        )}
        <label className="monitor-ai-choice">
          <input type="checkbox" checked={useLlm} disabled={busy || !options?.llm_available} onChange={(event) => setChoice(event.target.checked)} />
          <span>Preparar el plan con IA</span>
        </label>
        {options?.history_available === false && <Alert message="El servidor necesita una base de datos para guardar la sesión." />}
        {optionsError && <Alert message={monitoringError(optionsError)} />}
        {error && <Alert message={error} />}
        {options && <SituationComposer busy={busy}
          disabled={options.history_available === false || resumeSession !== null}
          useLlm={useLlm} onSend={(content, keywords) => void start(content, keywords)} />}
        {resumeSession && <Link className="text-link" href={`/monitoreo/${encodeURIComponent(resumeSession)}`}>Abrir la sesión creada</Link>}
        {optionsError && <button className="secondary-button" type="button" onClick={() => void mutate()}>Reintentar conexión</button>}
      </section>
    </div>
  );
}

interface ComposerProps {
  busy: boolean;
  disabled?: boolean;
  useLlm: boolean;
  onSend: (content: string, keywords: string[] | null) => void;
}

function SituationComposer({ busy, disabled, useLlm, onSend }: ComposerProps) {
  const [error, setError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled) return;
    setError("");
    const data = new FormData(event.currentTarget);
    const content = String(data.get("situation") ?? "").trim();
    const keywords = splitKeywords(String(data.get("keywords") ?? ""));
    if (content.length < 2) {
      setError("Describí la situación para preparar el plan.");
      return;
    }
    if (!useLlm && !validKeywords(keywords)) {
      setError("Ingresá entre 1 y 20 palabras clave de hasta 100 caracteres.");
      return;
    }
    onSend(content, useLlm ? null : keywords);
  }

  return (
    <form className="monitor-composer" onSubmit={submit}>
      <div className="field-block">
        <label htmlFor="monitor-situation">¿Qué situación querés monitorear?</label>
        <textarea id="monitor-situation" name="situation" rows={4} required minLength={2} maxLength={2000}
          placeholder="Ej. Quiero monitorear las reacciones al debate presidencial y a las propuestas económicas." />
      </div>
      {!useLlm && (
        <div className="field-block">
          <label htmlFor="monitor-keywords">Palabras clave separadas por coma</label>
          <input id="monitor-keywords" name="keywords" required placeholder="debate, propuestas económicas" />
        </div>
      )}
      {error && <Alert message={error} />}
      <div className="monitor-actions">
        <button className="primary-button" type="submit" disabled={busy || disabled}>
          {busy ? "Preparando plan…" : "Preparar plan"} <ArrowRight aria-hidden="true" />
        </button>
      </div>
    </form>
  );
}

const stateLabels: Record<MonitoringSession["status"], string> = {
  draft: "Por iniciar",
  planning: "Preparando el plan…",
  awaiting_approval: "Esperando aprobación",
  running: "Ejecutando el piloto…",
  completed: "Piloto completado",
  rejected: "Plan rechazado",
  failed: "Sesión interrumpida",
};

export function MonitoringWorkspace() {
  const { id } = useParams<{ id: string }>();
  const { data: session, error: loadError, mutate } = useSWR(
    sessionPath(id), requestJson<MonitoringSession>, {
      refreshInterval: (latest) => latest?.status === "running" || latest?.status === "planning" ? 1500 : 0,
      shouldRetryOnError: false,
    },
  );
  const [action, setAction] = useState<"planning" | "running" | "saving" | null>(null);
  const [error, setError] = useState("");
  const locked = useRef(false);

  async function update(next: () => Promise<MonitoringSession>, operation: typeof action) {
    if (locked.current) return;
    locked.current = true;
    setAction(operation);
    setError("");
    try {
      await mutate(await next(), { revalidate: false });
    } catch (err) {
      setError(monitoringError(err));
      await mutate().catch(() => undefined);
    } finally {
      locked.current = false;
      setAction(null);
    }
  }

  const isLocked = action !== null || session?.status === "running" || session?.status === "planning";
  const status = action === "planning" || action === "running" ? action : session?.status;

  return (
    <div className="monitor-workspace">
      <header className="monitor-heading">
        <div>
          <h1>Sesión de monitoreo</h1>
          <p>Conversación y resultados de la búsqueda piloto.</p>
        </div>
        <Link className="secondary-button" href="/"><Plus aria-hidden="true" />Nueva sesión</Link>
      </header>

      {loadError && <Alert message={monitoringError(loadError)} />}
      {error && <Alert message={error} />}
      {!session && !loadError && <p role="status">Cargando sesión…</p>}
      {session && (
        <section className="config-card monitor-thread" aria-label="Conversación">
          <div className="monitor-thread-header">
            <h2>Conversación</h2>
            <span className="monitor-status" role="status" aria-live="polite">
              {action === "saving" ? "Guardando…" : status && stateLabels[status]}
            </span>
          </div>
          {session.messages.map((message, index) => (
            <article className="monitor-message" key={index}>
              <strong>Vos</strong>
              <p>{message.content}</p>
            </article>
          ))}
          {session.status === "draft" && (
            <SituationComposer busy={isLocked} useLlm={session.use_llm} onSend={(content, keywords) => {
              void update(() => sendSituation(id, content, keywords), "planning");
            }} />
          )}
          {session.proposal && (
            <MonitoringProposal
              key={session.proposal.id}
              proposal={session.proposal}
              pending={session.status === "awaiting_approval"}
              busy={isLocked}
              onDecision={(decision) => update(
                () => resolveProposal(id, decision), decision.action === "approve" ? "running" : "saving",
              )}
            />
          )}
          {session.status === "rejected" && <p className="monitor-thread-note">El piloto no se ejecutó.</p>}
          {session.error && <Alert message={session.error} />}
          {session.review && (
            <div className="monitor-review">
              <h3>Revisión de la búsqueda</h3>
              <p>{session.review.reason}</p>
              {session.review.next_scope && (
                <button type="button" className="secondary-button" disabled={isLocked}
                  onClick={() => void update(() => proposeNextSearch(id), "saving")}>
                  Preparar otra búsqueda
                </button>
              )}
            </div>
          )}
        </section>
      )}
      {session?.result && <MonitoringResults result={session.result} />}
      {session?.previous_pilots?.map(({ proposal, result }, index) => (
        <details key={proposal.id}>
          <summary>Piloto anterior {index + 1} · {proposal.scope.theme}</summary>
          <MonitoringResults result={result} />
        </details>
      ))}
    </div>
  );
}

function MonitoringResults({ result }: { result: PilotResult }) {
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const titleId = useId();
  const { stats, topics, assignments, trace } = result;
  return (
    <section className="results-card monitor-results" aria-labelledby={titleId}>
      <h2 id={titleId}>Resultados del piloto</h2>
      {result.coverage && <MessageReview result={result} />}
      {result.live_coverage && <DownloadReview coverage={result.live_coverage} />}
      {stats.status === "no_matches" ? (
        <div className="inline-empty">La búsqueda no encontró mensajes. Podés empezar otra sesión con términos distintos.</div>
      ) : stats.status === "no_relevant" ? (
        <div className="inline-empty">Los mensajes recuperados quedaron fuera del análisis por relevancia.</div>
      ) : stats.status === "source_error" || stats.status === "incomplete_search" ? (
        <div className="inline-empty">La descarga quedó incompleta y no hay mensajes para analizar.</div>
      ) : stats.status === "analysis_error" ? (
        <div className="inline-empty">Se guardó el detalle de la descarga. El análisis no pudo completarse.</div>
      ) : (
        <>
          <p className="monitor-result-summary">
            {formatNumber(stats.n_tweets)} mensajes · {formatNumber(topics.length)} tópicos
            {stats.seconds === undefined ? "" : ` · ${formatSeconds(stats.seconds)}`}
          </p>
          {stats.status === "degraded" && <p className="monitor-thread-note">El análisis terminó con algunos pasos sin IA.</p>}
          <TopicTree topics={topics} selectedPath={selectedPath} onSelectPath={(path) => setSelectedPath(selectedPath === path ? null : path)} />
          <AssignmentTable assignments={assignments} selectedPath={selectedPath} onClearFilter={() => setSelectedPath(null)} />
          {trace.llm_calls !== undefined && (
            <p className="monitor-thread-note">
              {formatNumber(trace.llm_calls)} llamadas a IA
              {trace.cost_complete && trace.cost_usd !== undefined ? ` · Costo estimado ${formatUsd(trace.cost_usd)}` : ""}
            </p>
          )}
        </>
      )}
    </section>
  );
}

const downloadReasons = {
  complete: "Consultas finalizadas",
  tweet_limit: "Límite de tweets alcanzado",
  request_limit: "Límite de solicitudes alcanzado",
  time_limit: "Tiempo de descarga agotado",
  provider_error: "Error del proveedor",
  no_progress: "La paginación dejó de avanzar",
};
const queryStatuses = {
  pending: "Sin completar",
  finished: "Finalizada",
  no_progress: "Sin avance",
  provider_error: "Con error",
};

function DownloadReview({ coverage }: { coverage: LiveCoverage }) {
  return (
    <section className="monitor-review" aria-label="Descarga de X">
      <h3>Descarga de X</h3>
      <p>{coverage.unique} tweets únicos · {coverage.duplicates} duplicados · {coverage.requests} solicitudes · {formatUsd(coverage.estimated_cost_usd)} estimados</p>
      <p>{coverage.partial ? "Cobertura parcial · " : ""}{downloadReasons[coverage.reason]}
        {coverage.provider_error === "HTTP 429"
          ? " · TwitterAPI.io limitó las solicitudes (429)"
          : coverage.provider_error ? ` · ${coverage.provider_error}` : ""}
        {coverage.invalid ? ` · ${coverage.invalid} registros inválidos o fuera de la ventana` : ""}
      </p>
      {Boolean(coverage.rate_limit_hits) && (
        <p className="monitor-thread-note">
          Respuestas 429: {coverage.rate_limit_hits}
          {coverage.retry_after_seconds != null && ` · Espera antes de reintentar: ${coverage.retry_after_seconds} s`}
        </p>
      )}
      <details>
        <summary>Ver cobertura por consulta</summary>
        <ul className="monitor-keywords">
          {coverage.queries.map((item) => (
            <li key={item.query.query}>
              <code>{item.query.query}</code> · {queryStatuses[item.status]} · {item.received} recibidos
              {item.unique != null && ` · ${item.unique} únicos · ${item.relevant ?? 0} relevantes`}
              {item.additional_unique != null && ` · ${item.additional_unique} nuevos, ${item.additional_relevant ?? 0} relevantes`}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}

const relevanceLabels = { relevant: "Relevante", irrelevant: "Irrelevante", uncertain: "Dudoso" };
const sentimentLabels = { positive: "Positivo", negative: "Negativo", neutral: "Neutral", uncertain: "Indeterminado" };

function MessageReview({ result }: { result: PilotResult }) {
  const coverage = result.coverage;
  if (!coverage) return null;
  const reviews = result.tweet_reviews ?? [];
  return (
    <section className="monitor-review" aria-label="Relevancia de los mensajes">
      <h3>Revisión de mensajes</h3>
      <p className="monitor-result-summary">
        {formatNumber(coverage.retrieved)} recuperados · {formatNumber(coverage.included)} incluidos
        {" · "}{formatNumber(coverage.relevance.uncertain)} dudosos · {formatNumber(coverage.relevance.irrelevant)} excluidos
      </p>
      <details>
        <summary>Coincidencias por palabra clave</summary>
        <div className="table-scroll">
          <table className="assignment-table">
            <thead><tr><th scope="col">Palabra clave</th><th scope="col">Recuperados</th><th scope="col">Incluidos</th></tr></thead>
            <tbody>{Object.entries(coverage.retrieved_by_keyword).map(([word, count]) => (
              <tr key={word}><td>{word}</td><td>{formatNumber(count)}</td><td>{formatNumber(coverage.included_by_keyword[word])}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </details>
      {reviews.length > 0 && (
        <details>
          <summary>Ver revisión por mensaje</summary>
          <div className="table-scroll">
            <table className="assignment-table">
              <thead><tr><th scope="col">Mensaje</th><th scope="col">Relevancia</th><th scope="col">Menciones y hashtags</th><th scope="col">Sentimiento</th></tr></thead>
              <tbody>{reviews.map((review) => (
                <tr key={review.id}>
                  <td>{review.text}</td>
                  <td>{relevanceLabels[review.relevance]} <span className="tweet-id">{review.relevance_source === "model" ? "IA" : "Reglas locales"}</span></td>
                  <td>{[...review.mentions, ...review.hashtags].join(", ") || "—"}</td>
                  <td>{review.sentiment ? sentimentLabels[review.sentiment] : "—"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}
