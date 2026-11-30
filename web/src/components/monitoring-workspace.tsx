"use client";

import { useId, useMemo, useRef, useState, useTransition, type KeyboardEvent, type ReactNode } from "react";
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  useAui, useAuiState, useExternalStoreRuntime, type ThreadMessageLike,
} from "@assistant-ui/react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowDown, ArrowUp, CircleAlert, Clock3 } from "lucide-react";
import { FocoMark } from "@/components/app-shell";
import { AssignmentTable } from "@/components/assignment-table";
import { MonitoringProposal } from "@/components/monitoring-proposal";
import { TopicTree } from "@/components/topic-tree";
import { TraceTimeline } from "@/components/trace-view";
import { ApiError, fetchAnalysisOptions, historyErrorMessage, requestJson } from "@/lib/api";
import { formatNumber, formatSeconds, formatUsd } from "@/lib/format";
import {
  createSession, proposeNextSearch, resolveProposal, sendFollowup, sendSituation, sessionPath,
  type FollowupRequest, type LiveCoverage, type MonitoringSession, type PilotResult, type RecordedDecision,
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
  const [submitting, setSubmitting] = useState(false);
  const [navigating, startNavigation] = useTransition();
  const [error, setError] = useState("");
  const [resumeSession, setResumeSession] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<string | null>(null);
  const locked = useRef(false);
  const busy = submitting || navigating;
  const canStart = Boolean(options?.llm_available && options.history_available !== false && !resumeSession);

  async function start(content: string) {
    if (locked.current || navigating || !canStart) return false;
    locked.current = true;
    setSubmitting(true);
    setSubmitted(content);
    setError("");
    let session: MonitoringSession | null = null;
    try {
      session = await createSession();
      await sendSituation(session.id, content, null);
      const destination = `/monitoreo/${encodeURIComponent(session.id)}`;
      startNavigation(() => router.push(destination));
      return true;
    } catch (error) {
      setError(monitoringError(error));
      setResumeSession(session?.id ?? null);
      return false;
    } finally {
      setSubmitting(false);
      locked.current = false;
    }
  }

  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: [],
    convertMessage: (message) => message,
    isRunning: busy,
    isSendDisabled: !canStart,
    onNew: async ({ content }) => {
      const part = content[0];
      if (part?.type !== "text") return;
      const message = part.text.trim();
      if (message.length < 2 || !(await start(message))) runtime.thread.composer.setText(part.text);
    },
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className="monitor-workspace">
      <section className="chat-start" aria-label="Nueva conversación">
        <header className="monitor-heading chat-intro">
          <FocoMark />
          <h1>¿Qué conversación querés entender?</h1>
          <p>Contame qué pasó o qué tema querés analizar en X (Twitter). Te voy a mostrar el plan para que lo revises antes de buscar.</p>
        </header>
        {busy && submitted && <UserTurn>{submitted}</UserTurn>}
        {options?.history_available === false && <Alert message="El servidor necesita una base de datos para guardar la sesión." />}
        {options?.llm_available === false && <Alert message="Para preparar el plan, configurá un proveedor de IA en el servidor." />}
        {optionsError && <Alert message={monitoringError(optionsError)} />}
        {error && <Alert message={error} />}
        <SituationComposer busy={busy} readOnly={busy || !canStart} />
        {resumeSession && <Link className="text-link" href={`/monitoreo/${encodeURIComponent(resumeSession)}`}>Abrir la sesión creada</Link>}
        {optionsError && <button className="secondary-button" type="button" onClick={() => void mutate()}>Reintentar conexión</button>}
      </section>
    </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}

interface ComposerProps {
  busy?: boolean;
  hint?: string;
  readOnly?: boolean;
}

function SituationComposer({ busy = false, hint, readOnly = false }: ComposerProps) {
  const inputId = useId();
  const hintId = useId();
  const aui = useAui();
  const text = useAuiState((state) => state.composer.text);

  function handleEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return;
    const input = event.currentTarget;
    if (readOnly || event.repeat) {
      event.preventDefault();
      return;
    }
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      const { selectionStart, selectionEnd, maxLength, value } = input;
      if (value.length - (selectionEnd - selectionStart) < maxLength) {
        aui.composer.setText(`${value.slice(0, selectionStart)}\n${value.slice(selectionEnd)}`, { origin: "user" });
        requestAnimationFrame(() => input.setSelectionRange(selectionStart + 1, selectionStart + 1));
      }
      return;
    }
    if (!event.shiftKey && input.value.trim().length < 2) event.preventDefault();
  }

  return (
    <ComposerPrimitive.Root className="monitor-composer">
      <label className="sr-only" htmlFor={inputId}>Escribí un mensaje</label>
      <div className="chat-composer-bar">
        <ComposerPrimitive.Input id={inputId} minRows={1} maxRows={6} maxLength={2000}
          readOnly={readOnly} onKeyDown={handleEnter} addAttachmentOnPaste={false}
          cancelOnEscape={false} submitMode="enter"
          aria-describedby={hintId} placeholder="Escribí un mensaje…" />
        <ComposerPrimitive.Send className="chat-send-button" aria-label={busy ? "Enviando…" : "Enviar"}
          disabled={readOnly || text.trim().length < 2}>
          <ArrowUp aria-hidden="true" />
        </ComposerPrimitive.Send>
      </div>
      <p className={hint == null ? "chat-compose-hint chat-keyboard-hint" : "chat-compose-hint"} id={hintId}>
        {hint ?? <><kbd>Enter</kbd> para enviar <span aria-hidden="true">·</span> <kbd>Ctrl</kbd>+<kbd>Enter</kbd> para nueva línea</>}
      </p>
    </ComposerPrimitive.Root>
  );
}

const stateLabels: Record<MonitoringSession["status"], string | null> = {
  draft: "Por iniciar",
  planning: "Preparando el plan…",
  awaiting_approval: "Esperando aprobación",
  running: "Ejecutando la búsqueda…",
  completed: null,
  rejected: "Plan rechazado",
  failed: "Sesión interrumpida",
};

const composerHints: Record<Exclude<MonitoringSession["status"], "draft">, string> = {
  planning: "Preparando el plan…",
  awaiting_approval: "Podés aprobar, rechazar o pedir cambios desde el chat.",
  running: "Ejecutando la búsqueda y el análisis…",
  completed: "Preguntá por el resultado o pedí ajustar la búsqueda.",
  rejected: "Podés pedir un plan revisado o empezar otra sesión.",
  failed: "Revisá el error o pedí un ajuste del plan.",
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
  const [action, setAction] = useState<"planning" | "running" | "saving" | "replying" | null>(null);
  const { data: session, error: loadError, mutate } = useSWR(
    sessionPath(id), requestJson<MonitoringSession>, {
      refreshInterval: (latest) => action === "replying" || latest?.status === "running" || latest?.status === "planning" ? 1500 : 0,
      shouldRetryOnError: false,
    },
  );
  const [error, setError] = useState("");
  const [pendingTurn, setPendingTurn] = useState<FollowupRequest | null>(null);
  const retry = useRef<FollowupRequest | null>(null);
  const locked = useRef(false);

  async function update(next: () => Promise<MonitoringSession>, operation: typeof action) {
    if (locked.current) return false;
    locked.current = true;
    setAction(operation);
    setError("");
    try {
      await mutate(await next(), { revalidate: false });
      return true;
    } catch (err) {
      setError(monitoringError(err));
      await mutate().catch(() => undefined);
      return false;
    } finally {
      locked.current = false;
      setAction(null);
    }
  }

  const isLocked = action !== null || session?.status === "running" || session?.status === "planning";
  const status = action === "planning" || action === "running" ? action : session?.status;
  const mayFollowUp = Boolean(session?.use_llm && session.proposal && status !== "draft");
  const maySend = !isLocked && (Boolean(status === "draft" && session?.use_llm) || mayFollowUp);
  const timeline = useMemo(() => {
    const turns = session ? monitoringTurns(session) : [];
    if (pendingTurn && !turns.some((turn) => turn.id === `turn-user-${pendingTurn.id}`)) {
      turns.push({ kind: "message", id: `turn-user-${pendingTurn.id}`, content: pendingTurn.content });
    }
    return {
      turns: new Map(turns.map((turn) => [turn.id, turn])),
      messages: turns.map((turn): ThreadMessageLike => ({
        id: turn.id,
        role: turn.kind === "message" ? "user" : "assistant",
        content: "content" in turn ? turn.content : "",
      })),
    };
  }, [session, pendingTurn]);
  const runtime = useExternalStoreRuntime({
    messages: timeline.messages,
    convertMessage: (message) => message,
    isRunning: isLocked,
    isSendDisabled: !maySend,
    onNew: async ({ content }) => {
      const part = content[0];
      if (part?.type !== "text" || !session || locked.current || !maySend) return;
      const text = part.text.trim();
      if (text.length < 2) {
        runtime.thread.composer.setText(part.text);
        return;
      }
      if (session.status === "draft" && session.use_llm) {
        if (!(await update(() => sendSituation(id, text, null), "planning"))) runtime.thread.composer.setText(part.text);
        return;
      }
      if (!mayFollowUp || !session.proposal) return;
      const proposalId = session.proposal.id;
      const last = retry.current;
      const request: FollowupRequest = last?.proposal_id === proposalId && last.content === text
        ? last
        : {
          id: crypto.randomUUID(), proposal_id: proposalId, content: text,
          time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        };
      retry.current = request;
      setPendingTurn(request);
      if (await update(() => sendFollowup(id, request), "replying")) retry.current = null;
      else runtime.thread.composer.setText(part.text);
      setPendingTurn(null);
    },
  });
  const statusLabel = action === "saving" ? "Guardando…" : action === "replying" && status !== "running"
    ? "Foco Social está respondiendo…" : status ? stateLabels[status] : loadError ? "Sesión no disponible" : "Cargando sesión…";
  return (
    <AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className="monitor-workspace chat-session">
      <header className="monitor-heading chat-session-heading">
        <h1>{session?.proposal?.scope.theme ?? "Conversación"}</h1>
        {statusLabel && <span className="monitor-status" role="status" aria-live="polite">{statusLabel}</span>}
      </header>

      {loadError && <Alert message={monitoringError(loadError)} />}
      {error && <Alert message={error} />}
      {session && (
        <ThreadPrimitive.Viewport asChild>
        <section className="monitor-thread" aria-label="Hilo de la conversación">
          <ThreadPrimitive.Messages>{({ message }) => {
            const turn = timeline.turns.get(message.id);
            if (!turn) return null;
            if (turn.kind === "message") return <MessagePrimitive.Root className="chat-message-row"><UserTurn>{turn.content}</UserTurn></MessagePrimitive.Root>;
            if (turn.kind === "reply") return <MessagePrimitive.Root className="chat-message-row"><FocoTurn><p className="chat-followup">{turn.content}</p></FocoTurn></MessagePrimitive.Root>;
            if (turn.kind === "decision") return <MessagePrimitive.Root className="chat-message-row"><DecisionTurn record={turn.record} /></MessagePrimitive.Root>;
            if (turn.kind === "result") return <MessagePrimitive.Root className="chat-message-row"><FocoTurn><MonitoringResults result={turn.result} /></FocoTurn></MessagePrimitive.Root>;
            const pending = turn.current && session.status === "awaiting_approval";
            const widget = (
              <MonitoringProposal proposal={turn.proposal} pending={pending} busy={isLocked}
                onDecision={(decision) => update(
                  () => resolveProposal(id, decision), decision.action === "approve" ? "running" : "saving",
                )}
              />
            );
            return (
              <MessagePrimitive.Root className="chat-message-row"><FocoTurn>
                {turn.current ? widget : <details className="chat-previous-plan">
                  <summary>{turn.replaced ? "Plan reemplazado" : "Ver plan anterior"} · {turn.proposal.scope.theme}</summary>
                  {widget}
                </details>}
              </FocoTurn></MessagePrimitive.Root>
            );
          }}</ThreadPrimitive.Messages>
          {session.status === "rejected" && <p className="monitor-thread-note">La búsqueda no se ejecutó.</p>}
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
          <ThreadPrimitive.ScrollToBottom className="chat-scroll-button" aria-label="Ir al último mensaje">
            <ArrowDown aria-hidden="true" />
          </ThreadPrimitive.ScrollToBottom>
        </section>
        </ThreadPrimitive.Viewport>
      )}
      <div className="chat-compose-dock">
        <SituationComposer
          readOnly={!maySend}
          busy={action === "planning" || action === "replying"}
          hint={session && !session.use_llm
            ? status === "draft" ? "Este borrador se creó sin IA. Iniciá una nueva sesión." : "Usá los controles de esta sesión."
            : status === "draft" ? undefined
              : status ? composerHints[status] : loadError ? "Abrí otra sesión para continuar." : "Cargando sesión…"}
        />
      </div>
    </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}

const executionLabels = {
  run: "Búsqueda y análisis",
  plan_queries: "Preparar consultas",
  probe: "Comprobar términos",
  retrieve: "Recuperar mensajes",
  search: "Buscar mensajes",
  review_tweets: "Revisar relevancia y sentimiento",
  split_topic: "Detectar y refinar tópicos",
  "fit.kmeans": "Agrupar mensajes",
  degraded: "Completada con limitaciones",
  no_matches: "Sin coincidencias",
  no_relevant: "Sin mensajes relevantes",
  incomplete_search: "Descarga incompleta",
  source_error: "Error de descarga",
  analysis_error: "Error de análisis",
};

function MonitoringResults({ result }: { result: PilotResult }) {
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [view, setView] = useState<"topics" | "tweets" | "coverage" | "execution">("topics");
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
    { id: "execution", label: "Ejecución" },
  ] as const;
  return (
    <section className="monitor-results" aria-labelledby={titleId}>
      <h2 id={titleId}>Resultados de la búsqueda</h2>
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
        {view === "execution" && (result.trace_spans?.length
          ? <TraceTimeline summary={trace} spans={result.trace_spans} labels={executionLabels} />
          : <p className="inline-empty">Esta búsqueda no tiene pasos de ejecución guardados.</p>)}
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
