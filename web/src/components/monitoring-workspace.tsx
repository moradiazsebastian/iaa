"use client";

import { useId, useRef, useState, useTransition, type FormEvent, type ReactNode } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowUp, CircleAlert, Clock3 } from "lucide-react";
import { FocoMark } from "@/components/app-shell";
import { AssignmentTable } from "@/components/assignment-table";
import { MonitoringProposal } from "@/components/monitoring-proposal";
import { TopicTree } from "@/components/topic-tree";
import { ApiError, fetchAnalysisOptions, historyErrorMessage, requestJson } from "@/lib/api";
import { formatNumber, formatSeconds, formatUsd } from "@/lib/format";
import { splitKeywords, validKeywords } from "@/lib/monitoring-input";
import {
  createSession, proposeNextSearch, resolveProposal, sendSituation, sessionPath,
  type LiveCoverage, type MonitoringSession, type PilotResult, type RecordedDecision, type TweetSource,
} from "@/lib/monitoring";
import { monitoringTurns } from "@/lib/monitoring-thread";

function monitoringError(error: unknown) {
  if (error instanceof ApiError && error.status === 422) return "Revisá los datos ingresados.";
  return historyErrorMessage(error);
}

function Alert({ message }: { message: string }) {
  return <p className="run-alert" role="alert"><CircleAlert aria-hidden="true" />{message}</p>;
}

function FocoTurn({ children }: { children: ReactNode }) {
  return (
    <article className="chat-foco-turn" aria-label="Foco Social">
      <FocoMark />
      <div className="chat-turn-content">{children}</div>
    </article>
  );
}

function UserTurn({ children }: { children: ReactNode }) {
  return <article className="monitor-message" aria-label="Vos"><p>{children}</p></article>;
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
  const [submitted, setSubmitted] = useState<string | null>(null);
  const locked = useRef(false);
  const busy = submitting || navigating;
  const useLlm = Boolean(options?.llm_available && (choice ?? true));

  async function start(content: string, keywords: string[] | null) {
    if (locked.current || navigating) return;
    locked.current = true;
    setSubmitting(true);
    setSubmitted(content);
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
      <section className="chat-start" aria-label="Nueva conversación">
        <header className="monitor-heading chat-intro">
          <FocoMark />
          <h1>¿Qué conversación querés entender?</h1>
          <p>Contame qué pasó o qué tema te interesa. Te voy a mostrar el plan para que lo revises antes de buscar.</p>
        </header>
        {busy && submitted && <UserTurn>{submitted}</UserTurn>}
        {options?.history_available === false && <Alert message="El servidor necesita una base de datos para guardar la sesión." />}
        {optionsError && <Alert message={monitoringError(optionsError)} />}
        {error && <Alert message={error} />}
        {options && <SituationComposer busy={busy}
          disabled={options.history_available === false || resumeSession !== null}
          useLlm={useLlm} onSend={(content, keywords) => void start(content, keywords)}>
          {options.live_search_available && (
            <label className="chat-source-choice">
              <span className="sr-only">Fuente</span>
              <select value={source} disabled={busy}
                onChange={(event) => setSource(event.target.value as TweetSource)}>
                <option value="dataset">Dataset local</option>
                <option value="twitterapi">Búsqueda en vivo en X</option>
              </select>
            </label>
          )}
          <label className="monitor-ai-choice">
            <input type="checkbox" checked={useLlm} disabled={busy || !options.llm_available} onChange={(event) => setChoice(event.target.checked)} />
            <span>Preparar el plan con IA</span>
          </label>
        </SituationComposer>}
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
  children?: ReactNode;
}

function SituationComposer({ busy, disabled, useLlm, onSend, children }: ComposerProps) {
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
      <label className="sr-only" htmlFor="monitor-situation">¿Qué situación querés monitorear?</label>
      <textarea id="monitor-situation" name="situation" rows={3} required minLength={2} maxLength={2000}
        readOnly={busy || disabled} placeholder="Ej. ¿Qué se dijo en X sobre el debate de anoche?" />
      {!useLlm && (
        <div className="field-block">
          <label htmlFor="monitor-keywords">Palabras clave separadas por coma</label>
          <input id="monitor-keywords" name="keywords" required placeholder="debate, propuestas económicas" />
        </div>
      )}
      {error && <Alert message={error} />}
      <div className="chat-composer-bar">
        {children && <div className="chat-composer-options">{children}</div>}
        <button className="primary-button" type="submit" disabled={busy || disabled}>
          {busy ? "Preparando plan…" : "Preparar plan"} <ArrowUp aria-hidden="true" />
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

const composerHints: Record<Exclude<MonitoringSession["status"], "draft">, string> = {
  planning: "Preparando el plan…",
  awaiting_approval: "Aprobá, editá o rechazá el plan en el hilo.",
  running: "Ejecutando la búsqueda y el análisis…",
  completed: "Podés revisar el resultado y las acciones disponibles en el hilo.",
  rejected: "El plan se rechazó. Podés empezar otra sesión.",
  failed: "Revisá el mensaje de la sesión para continuar.",
};

function DecisionTurn({ record }: { record: RecordedDecision }) {
  const when = new Date(record.resolved_at);
  const action = record.decision.action;
  return (
    <div className="chat-decision">
      <Clock3 aria-hidden="true" />
      <span>{action === "approve" ? "Aprobaste el plan" : action === "reject" ? "Rechazaste el plan" : "Editaste el plan"}</span>
      <time dateTime={record.resolved_at}>{when.toLocaleString("es-AR", { dateStyle: "medium", timeStyle: "short" })}</time>
    </div>
  );
}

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
    <div className="monitor-workspace chat-session">
      <header className="monitor-heading chat-session-heading">
        <h1>{session?.proposal?.scope.theme ?? "Conversación"}</h1>
        <span className="monitor-status" role="status" aria-live="polite">
          {action === "saving" ? "Guardando…" : status ? stateLabels[status] : loadError ? "Sesión no disponible" : "Cargando sesión…"}
        </span>
      </header>

      {loadError && <Alert message={monitoringError(loadError)} />}
      {error && <Alert message={error} />}
      {session && (
        <section className="monitor-thread" aria-label="Hilo de la conversación">
          {monitoringTurns(session).map((turn) => {
            if (turn.kind === "message") return <UserTurn key={turn.id}>{turn.content}</UserTurn>;
            if (turn.kind === "decision") return <DecisionTurn key={turn.id} record={turn.record} />;
            if (turn.kind === "result") return <FocoTurn key={turn.id}><MonitoringResults result={turn.result} /></FocoTurn>;
            const pending = turn.current && session.status === "awaiting_approval";
            const widget = (
              <MonitoringProposal proposal={turn.proposal} pending={pending} busy={isLocked}
                onDecision={(decision) => update(
                  () => resolveProposal(id, decision), decision.action === "approve" ? "running" : "saving",
                )}
              />
            );
            return (
              <FocoTurn key={turn.id}>
                {turn.current ? widget : <details className="chat-previous-plan">
                  <summary>Ver plan anterior · {turn.proposal.scope.theme}</summary>
                  {widget}
                </details>}
              </FocoTurn>
            );
          })}
          {session.status === "rejected" && <p className="monitor-thread-note">El piloto no se ejecutó.</p>}
          {session.error && <Alert message={session.error} />}
          {session.review && (
            <FocoTurn>
              <p className="chat-followup">{session.review.reason}</p>
              {session.review.next_scope && (
                <button type="button" className="secondary-button" disabled={isLocked}
                  onClick={() => void update(() => proposeNextSearch(id), "saving")}>
                  Preparar otra búsqueda
                </button>
              )}
            </FocoTurn>
          )}
        </section>
      )}
      {session && (
        <div className="chat-compose-dock">
          {status === "draft" ? (
            <SituationComposer busy={isLocked} useLlm={session.use_llm} onSend={(content, keywords) => {
              void update(() => sendSituation(id, content, keywords), "planning");
            }} />
          ) : status && <p className="chat-compose-hint">{composerHints[status]}</p>}
        </div>
      )}
    </div>
  );
}

function MonitoringResults({ result }: { result: PilotResult }) {
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [view, setView] = useState<"topics" | "tweets" | "coverage">("topics");
  const tweetsButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const panelId = useId();
  const { stats, topics, assignments, trace } = result;
  const emptyMessage = {
    no_matches: "La búsqueda no encontró mensajes en el alcance aprobado.",
    no_relevant: "Los mensajes recuperados quedaron fuera del análisis por relevancia.",
    source_error: "La descarga quedó incompleta y no hay mensajes para analizar.",
    incomplete_search: "La descarga quedó incompleta y no hay mensajes para analizar.",
    analysis_error: "Se guardó el detalle de la descarga. El análisis no pudo completarse.",
    succeeded: null,
    degraded: null,
  }[stats.status];
  const views = [
    { id: "topics", label: "Tópicos" },
    { id: "tweets", label: "Tweets" },
    { id: "coverage", label: "Cobertura" },
  ] as const;
  return (
    <section className="monitor-results" aria-labelledby={titleId}>
      <h2 id={titleId}>Resultados del piloto</h2>
      <p className="monitor-result-summary">
        {formatNumber(stats.n_tweets)} mensajes · {formatNumber(topics.length)} tópicos
        {stats.seconds === undefined ? "" : ` · ${formatSeconds(stats.seconds)}`}
      </p>
      {emptyMessage && <p className="chat-result-notice">{emptyMessage}</p>}
      {result.live_coverage?.partial && <p className="chat-result-notice">La descarga tuvo cobertura parcial.</p>}
      {stats.status === "degraded" && <p className="monitor-thread-note">El análisis terminó con algunos pasos sin IA.</p>}
      <div className="chat-result-views" role="group" aria-label="Vistas del resultado">
        {views.map(({ id, label }) => (
          <button type="button" key={id} ref={id === "tweets" ? tweetsButton : undefined}
            aria-pressed={view === id} aria-controls={panelId} onClick={() => setView(id)}>
            {label}
          </button>
        ))}
      </div>
      <div id={panelId} className="chat-result-panel">
        {view === "topics" && !emptyMessage && (
          <TopicTree topics={topics} selectedPath={selectedPath} onSelectPath={(path) => {
            setSelectedPath(path);
            setView("tweets");
            tweetsButton.current?.focus();
          }} />
        )}
        {view === "tweets" && (
          <>
            <AssignmentTable assignments={assignments} selectedPath={selectedPath} onClearFilter={() => setSelectedPath(null)} />
            {result.coverage && <MessageReview result={result} />}
          </>
        )}
        {view === "coverage" && (
          <>
            {result.live_coverage && <DownloadReview coverage={result.live_coverage} />}
            {result.coverage && <KeywordCoverage coverage={result.coverage} />}
            {trace.llm_calls !== undefined && (
              <p className="monitor-thread-note">
                {formatNumber(trace.llm_calls)} llamadas a IA
                {trace.cost_complete && trace.cost_usd !== undefined ? ` · Costo estimado ${formatUsd(trace.cost_usd)}` : ""}
              </p>
            )}
            {!result.live_coverage && !result.coverage && trace.llm_calls === undefined && (
              <p className="monitor-thread-note">Esta corrida no tiene datos de cobertura guardados.</p>
            )}
          </>
        )}
      </div>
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

function KeywordCoverage({ coverage }: { coverage: NonNullable<PilotResult["coverage"]> }) {
  return (
    <div className="monitor-review">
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
    </div>
  );
}
