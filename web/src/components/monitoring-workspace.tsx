"use client";

import { useEffect, useId, useMemo, useRef, useState, useTransition, type KeyboardEvent, type ReactNode } from "react";
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  useAui, useAuiState, useExternalStoreRuntime, type ThreadMessageLike,
} from "@assistant-ui/react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { ArrowDown, ArrowUp, CircleAlert, Clock3 } from "lucide-react";
import { FocoMark } from "@/components/app-shell";
import { AssignmentTable } from "@/components/assignment-table";
import { ChatMarkdown } from "@/components/chat-markdown";
import { MonitoringProposal } from "@/components/monitoring-proposal";
import { TopicTree } from "@/components/topic-tree";
import { TraceTimeline } from "@/components/trace-view";
import { ApiError, fetchAnalysisOptions, historyErrorMessage } from "@/lib/api";
import { formatNumber, formatSeconds, formatUsd } from "@/lib/format";
import {
  createSession, fetchMonitoringSession, proposeAnalysis, resolveProposal, sendFollowup, sendSituation, sessionPath,
  type AnalysisRequest, type Classifier, type FollowupRequest, type LiveCoverage, type MonitoringSession, type MonitoringSummary, type PilotResult, type RecordedDecision,
} from "@/lib/monitoring";
import { monitoringRefreshInterval, monitoringStatus, type MonitoringAction } from "@/lib/monitoring-status";
import { initialPlanReplyId, monitoringTurns } from "@/lib/monitoring-thread";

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
  const { mutate: cacheSession } = useSWRConfig();
  const { data: options, error: optionsError, mutate } = useSWR("/api/options", fetchAnalysisOptions, {
    shouldRetryOnError: false,
  });
  const [submitting, setSubmitting] = useState(false);
  const [navigating, startNavigation] = useTransition();
  const [error, setError] = useState("");
  const [resumeSession, setResumeSession] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<string | null>(null);
  const [streamText, setStreamText] = useState("");
  const locked = useRef(false);
  const busy = submitting || navigating;
  const canStart = Boolean(options?.llm_available && options.history_available !== false && !resumeSession);

  async function start(content: string) {
    if (locked.current || navigating || !canStart) return false;
    locked.current = true;
    setSubmitting(true);
    setSubmitted(content);
    setStreamText("");
    setError("");
    let session: MonitoringSession | null = null;
    try {
      session = await createSession();
      const saved = await sendSituation(session.id, crypto.randomUUID(), content, (text) => setStreamText((current) => current + text));
      await cacheSession(sessionPath(session.id), saved, { revalidate: false });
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
          <p>Contame qué tema querés analizar en X (Twitter) o preguntame cómo funciona. Vas a poder revisar el plan antes de buscar.</p>
        </header>
        {busy && submitted && <UserTurn>{submitted}</UserTurn>}
        {busy && streamText && <FocoTurn><ChatMarkdown className="chat-followup">{streamText}</ChatMarkdown></FocoTurn>}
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

const composerHints: Record<Exclude<MonitoringSession["status"], "draft">, string> = {
  planning: "Podés revisar el plan cuando esté listo.",
  awaiting_approval: "Podés aprobar, rechazar o pedir cambios desde el chat.",
  running: "Podés retomar el chat cuando termine la ejecución.",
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
  const [action, setAction] = useState<MonitoringAction>(null);
  const { data: session, error: loadError, mutate } = useSWR(
    sessionPath(id), fetchMonitoringSession, {
      refreshInterval: (latest) => monitoringRefreshInterval(latest, action),
      shouldRetryOnError: false,
    },
  );
  const [error, setError] = useState("");
  const [pendingTurn, setPendingTurn] = useState<{ id: string; content: string } | null>(null);
  const [streamText, setStreamText] = useState("");
  const retry = useRef<FollowupRequest | null>(null);
  const retryOpening = useRef<{ id: string; content: string } | null>(null);
  const locked = useRef(false);

  async function update(next: () => Promise<MonitoringSession>, operation: typeof action) {
    if (locked.current) return false;
    locked.current = true;
    setAction(operation);
    setStreamText("");
    setError("");
    try {
      const saved = await next();
      setStreamText("");
      await mutate(saved, { revalidate: false });
      return true;
    } catch (err) {
      setError(monitoringError(err));
      await mutate().catch(() => undefined);
      return false;
    } finally {
      locked.current = false;
      setAction(null);
      setStreamText("");
    }
  }

  function appendText(text: string) {
    setStreamText((current) => current + text);
  }

  const isLocked = action !== null || session?.status === "running" || session?.status === "planning";
  const status = action === "planning" || action === "running" ? action : session?.status;
  const mayRequestSuggestion = Boolean(session?.review?.next_scope && (status === "completed" || status === "failed"));
  const mayFollowUp = Boolean(session?.proposal && status !== "draft" && (session.use_llm || mayRequestSuggestion));
  const maySend = !isLocked && (Boolean(status === "draft" && session?.use_llm) || mayFollowUp);
  const timeline = useMemo(() => {
    const turns = session ? monitoringTurns(session) : [];
    if (pendingTurn && !turns.some((turn) => turn.id === `turn-user-${pendingTurn.id}`)) {
      turns.push({ kind: "message", id: `turn-user-${pendingTurn.id}`, content: pendingTurn.content });
    }
    const replyId = pendingTurn ? `turn-reply-${pendingTurn.id}`
      : action === "planning" ? initialPlanReplyId : "streaming-reply";
    const committed = turns.some((turn) => turn.id === replyId)
      || (session?.status === "completed" && session.review?.narration === streamText.trim());
    if (streamText && !committed) turns.push({ kind: "reply", id: replyId, content: streamText });
    return {
      turns: new Map(turns.map((turn) => [turn.id, turn])),
      messages: turns.map((turn): ThreadMessageLike => ({
        id: turn.id,
        role: turn.kind === "message" ? "user" : "assistant",
        content: "content" in turn ? turn.content : "",
      })),
    };
  }, [session, pendingTurn, streamText, action]);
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
        const last = retryOpening.current;
        const turn = last?.content === text ? last : { id: crypto.randomUUID(), content: text };
        retryOpening.current = turn;
        setPendingTurn(turn);
        if (await update(() => sendSituation(id, turn.id, text, appendText), "planning")) retryOpening.current = null;
        else runtime.thread.composer.setText(part.text);
        setPendingTurn(null);
        return;
      }
      if (!mayFollowUp || !session.proposal) return;
      const proposalId = session.pending_analysis?.id ?? session.proposal.id;
      const last = retry.current;
      const request: FollowupRequest = last?.proposal_id === proposalId && last.content === text
        ? last
        : {
          id: crypto.randomUUID(), proposal_id: proposalId, content: text,
          time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        };
      retry.current = request;
      setPendingTurn(request);
      if (await update(() => sendFollowup(id, request, appendText), "replying")) retry.current = null;
      else runtime.thread.composer.setText(part.text);
      setPendingTurn(null);
    },
  });
  const { label: statusLabel, busy: statusBusy } = monitoringStatus(session, action, Boolean(loadError));
  return (
    <AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className="monitor-workspace chat-session">
      <header className="monitor-heading chat-session-heading">
        <h1>{session?.proposal?.scope.theme ?? "Conversación"}</h1>
        <div className="chat-session-tools">
          <div className="monitor-status-region" role="status" aria-live="polite" aria-atomic="true">
            {statusLabel && !statusBusy && <span className="monitor-status">{statusLabel}</span>}
          </div>
          {session?.summary && (session.summary.rounds.length > 0 || session.summary.limit_usd != null || session.initial_exploration) && (
            <SessionSummaryButton summary={session.summary} exploration={session.initial_exploration} />
          )}
        </div>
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
            if (turn.kind === "reply") return <MessagePrimitive.Root className="chat-message-row"><FocoTurn><ChatMarkdown className="chat-followup">{turn.content}</ChatMarkdown></FocoTurn></MessagePrimitive.Root>;
            if (turn.kind === "decision") return <MessagePrimitive.Root className="chat-message-row"><DecisionTurn record={turn.record} /></MessagePrimitive.Root>;
            if (turn.kind === "result") return <MessagePrimitive.Root className="chat-message-row"><FocoTurn>
              <MonitoringResults result={turn.result}>
                {turn.current && session.status === "completed" && Boolean(turn.result.tweet_reviews?.length) && (
                  <ReclassificationForm classifiers={session.proposal?.classification_options ?? ["local"]}
                    busy={isLocked} onSubmit={(request) => void update(() => proposeAnalysis(id, request), "saving")} />
                )}
              </MonitoringResults>
            </FocoTurn></MessagePrimitive.Root>;
            if (turn.kind === "review") {
              const { review } = turn;
              const splitPath = review.split_topic_path;
              return <MessagePrimitive.Root className="chat-message-row"><FocoTurn>
                <ChatMarkdown className="chat-followup">{review.narration || review.reason}</ChatMarkdown>
                {review.trace && Boolean(review.trace_spans?.length) && (
                  <details className="monitor-review"><summary>Ver ejecución de la autorrevisión</summary>
                    <TraceTimeline summary={review.trace} spans={review.trace_spans ?? []} labels={executionLabels} />
                  </details>
                )}
                {turn.current && mayRequestSuggestion && !session.pending_analysis && (
                  <p className="chat-followup">Si querés seguir, escribí «Prepará la búsqueda sugerida».</p>
                )}
                {turn.current && review.explorer_suggested && !session.pending_analysis && session.status === "completed" && (
                  <p className="chat-followup">Podés pedirme que explore una muestra de esta ronda para buscar otros temas.</p>
                )}
                {turn.current && splitPath && !session.pending_analysis && session.status === "completed" && (
                  <button type="button" className="secondary-button" disabled={isLocked}
                    onClick={() => void update(() => proposeAnalysis(id, { kind: "split_topic", topic_path: splitPath }), "saving")}>
                    Preparar división del tópico {splitPath}
                  </button>
                )}
              </FocoTurn></MessagePrimitive.Root>;
            }
            if (turn.kind === "analysis") {
              const { proposal, execution } = turn;
              const title = {
                split_topic: "Dividir tópico",
                reclassify: "Reclasificar mensajes",
                explore_topics: "Explorar con BERTopic Explorer",
              }[proposal.scope.kind];
              return <MessagePrimitive.Root className="chat-message-row"><FocoTurn>
                <section className="monitor-proposal" aria-label={title}>
                  <h3>{title}</h3>
                  <ChatMarkdown>{proposal.reason}</ChatMarkdown>
                  <p className="monitor-thread-note">{formatNumber(proposal.messages)} mensajes guardados · {proposal.max_llm_calls} llamadas previstas a IA · descarga {formatUsd(0)}</p>
                  <p className="monitor-thread-note">{proposal.estimated_llm_cost_usd == null ? "Costo de IA sin estimación disponible" : `Costo estimado de IA ${formatUsd(proposal.estimated_llm_cost_usd)}`}{proposal.max_cost_usd != null ? ` · Límite de IA ${formatUsd(proposal.max_cost_usd)}` : ""}</p>
                  {proposal.scope.kind === "reclassify" && <p>{classifierLabels[proposal.scope.classification]}{proposal.scope.sentiment_target ? ` · ${proposal.scope.sentiment_target}` : ""}</p>}
                  {execution ? (
                    <>
                      <ChatMarkdown className="monitor-thread-note">{execution.reason}</ChatMarkdown>
                      {execution.explorer_topics?.map((topic) => (
                        <details key={topic.topic_id}>
                          <summary>{topic.name} · {formatNumber(topic.count)} mensajes</summary>
                          {topic.description && <ChatMarkdown>{topic.description}</ChatMarkdown>}
                          {topic.keywords.length > 0 && <p>{topic.keywords.join(", ")}</p>}
                          {topic.representative_docs.map((message, index) => <blockquote key={index}>{message}</blockquote>)}
                        </details>
                      ))}
                      {Boolean(execution.trace_spans?.length) && execution.trace && (
                        <details><summary>Ver ejecución de la acción</summary>
                          <TraceTimeline summary={execution.trace} spans={execution.trace_spans ?? []} labels={executionLabels} />
                        </details>
                      )}
                    </>
                  ) : <div className="monitor-actions">
                    <button type="button" className="primary-button" disabled={isLocked}
                      onClick={() => void update(() => resolveProposal(id, { action: "approve", proposal_id: proposal.id }, appendText), "running")}>Aprobar y ejecutar</button>
                    <button type="button" className="secondary-button" disabled={isLocked}
                      onClick={() => void update(() => resolveProposal(id, { action: "reject", proposal_id: proposal.id }, appendText), "saving")}>Rechazar</button>
                  </div>}
                </section>
              </FocoTurn></MessagePrimitive.Root>;
            }
            const pending = turn.current && !session.pending_analysis && session.status === "awaiting_approval";
            const widget = (
              <MonitoringProposal proposal={turn.proposal} pending={pending} busy={isLocked} narrated={turn.narrated}
                onDecision={(decision) => update(
                  () => resolveProposal(id, decision, appendText), decision.action === "approve" ? "running" : "saving",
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
          <ThreadPrimitive.ScrollToBottom className="chat-scroll-button" aria-label="Ir al último mensaje">
            <ArrowDown aria-hidden="true" />
          </ThreadPrimitive.ScrollToBottom>
        </section>
        </ThreadPrimitive.Viewport>
      )}
      <div className="chat-compose-dock">
        <div className="chat-progress-message" role="status" aria-live="polite" aria-atomic="true">
          {statusBusy && statusLabel && !streamText && <FocoTurn>
            <span className="monitor-status">
              <span className="monitor-status-spinner" aria-hidden="true" />
              {statusLabel}
            </span>
          </FocoTurn>}
        </div>
        <SituationComposer
          readOnly={!maySend}
          busy={action === "planning" || action === "replying"}
          hint={session && !session.use_llm && mayRequestSuggestion
            ? "Escribí «Prepará la búsqueda sugerida» para seguir."
            : session && !session.use_llm
            ? status === "draft" ? "Este borrador se creó sin IA. Iniciá una nueva sesión." : "Usá los controles de esta sesión."
            : status === "draft" ? undefined
              : status ? composerHints[status] : loadError ? "Abrí otra sesión para continuar." : "Cargando sesión…"}
        />
      </div>
    </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}

const classifierLabels: Record<Classifier, string> = {
  local: "Reglas locales", structured: "Modelo con salida estructurada", decisions: "API Decisions",
};

function SessionSummaryButton({ summary, exploration }: {
  summary: MonitoringSummary;
  exploration?: MonitoringSession["initial_exploration"];
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [hovered, setHovered] = useState(false);
  const [pinned, setPinned] = useState(false);
  const open = hovered || pinned;
  useEffect(() => {
    if (!open) return;
    function closeOnEscape(event: globalThis.KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const button = trigger.current;
      if (button?.parentElement?.contains(document.activeElement)) button.focus();
      setPinned(false);
      setHovered(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [open]);
  return <div className="chat-summary-disclosure"
    onPointerEnter={(event) => { if (event.pointerType === "mouse") setHovered(true); }}
    onPointerLeave={() => setHovered(false)}
    onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setPinned(false); }}>
    <button ref={trigger} type="button" className="secondary-button chat-summary-trigger" aria-expanded={open} aria-controls={id}
      onClick={() => {
        if (pinned) setHovered(false);
        setPinned(!pinned);
      }}>Resumen de la sesión</button>
    <div id={id} className="chat-summary-popover" hidden={!open}><SessionSummary summary={summary} exploration={exploration} /></div>
  </div>;
}

function SessionSummary({ summary, exploration }: {
  summary: MonitoringSummary;
  exploration?: MonitoringSession["initial_exploration"];
}) {
  return <section className="monitor-proposal" aria-label="Resumen de la sesión">
    <h3>Resumen de la sesión</h3>
    <p>{formatNumber(summary.rounds.length)} rondas · {formatNumber(summary.unique_messages)} mensajes únicos · {formatNumber(summary.unique_relevant)} relevantes</p>
    <p>{summary.cost_complete ? "Costo estimado" : "Costo estimado parcial"} {formatUsd(summary.known_total_usd)}
      {summary.limit_usd != null && ` · Presupuesto ${formatUsd(summary.limit_usd)}`}
      {summary.remaining_usd != null && ` · Saldo ${formatUsd(summary.remaining_usd)}`}
    </p>
    <details className="monitor-review">
      <summary>Ver aporte de las rondas y costos</summary>
      <p>Descargas {formatUsd(summary.download_cost_usd)} · IA {formatUsd(summary.llm_cost_usd)} en {formatNumber(summary.llm_calls)} llamadas</p>
      {exploration && <p>Exploración inicial en X · {formatNumber(exploration.coverage.unique)} mensajes de contexto · {formatUsd(summary.exploration_cost_usd ?? 0)}</p>}
      <ol>{summary.rounds.map((round, index) => <li key={round.search_id}>
        <strong>Ronda {index + 1}</strong> · {formatNumber(round.new_messages)} mensajes nuevos de {formatNumber(round.unique_messages)} recuperados
        {round.new_relevant != null && ` · ${formatNumber(round.new_relevant)} relevantes detectados por primera vez`}
        {round.new_topic_labels.length > 0 && <p>Títulos de tópicos nuevos: {round.new_topic_labels.join(", ")}.</p>}
        {round.coverage_gap && <p>{round.coverage_gap}</p>}
      </li>)}</ol>
    </details>
  </section>;
}

function ReclassificationForm({ classifiers, busy, onSubmit }: {
  classifiers: Classifier[]; busy: boolean; onSubmit: (request: AnalysisRequest) => void;
}) {
  const [classifier, setClassifier] = useState<Classifier>(classifiers[0]);
  return <details className="monitor-review">
    <summary>Reclasificar mensajes guardados</summary>
    <form className="monitor-scope-form" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      onSubmit({ kind: "reclassify", classification: classifier,
        sentiment_target: classifier === "local" ? null : String(data.get("sentiment") ?? "").trim() || null });
    }}>
      <label>Clasificador <select value={classifier} onChange={(event) => setClassifier(event.target.value as Classifier)}>
        {classifiers.map((mode) => <option key={mode} value={mode}>{classifierLabels[mode]}</option>)}
      </select></label>
      {classifier !== "local" && <label>Aspecto para analizar sentimiento <input name="sentiment" maxLength={100} /></label>}
      <button type="submit" className="secondary-button" disabled={busy}>Preparar reclasificación</button>
    </form>
  </details>;
}

const executionLabels = {
  run: "Búsqueda y análisis",
  plan_queries: "Preparar consultas",
  probe: "Comprobar términos",
  retrieve: "Recuperar mensajes",
  search: "Buscar mensajes",
  review_tweets: "Revisar relevancia y sentimiento",
  review_search: "Evaluar hallazgos y cobertura",
  split_topic: "Detectar y refinar tópicos",
  "fit.kmeans": "Agrupar mensajes",
  "fit.bertopic": "Agrupar mensajes con BERTopic",
  "fit.bertopic_explorer": "Explorar la muestra con BERTopic Explorer",
  degraded: "Completada con limitaciones",
  no_matches: "Sin coincidencias",
  no_relevant: "Sin mensajes relevantes",
  incomplete_search: "Descarga incompleta",
  source_error: "Error de descarga",
  analysis_error: "Error de análisis",
};

function MonitoringResults({ result, children }: { result: PilotResult; children?: ReactNode }) {
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [view, setView] = useState<"topics" | "tweets" | "coverage" | "execution">("topics");
  const [versionId, setVersionId] = useState("");
  const tweetsButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const panelId = useId();
  const { stats, trace } = result;
  const previous = result.topic_versions?.find((version) => version.id === versionId);
  const topics = previous?.topics ?? result.topics;
  const assignments = useMemo(() => {
    if (!previous) return result.assignments;
    const names = new Map(previous.topics.map(({ path, name }) => [path, name]));
    const texts = new Map([...result.assignments, ...(result.tweet_reviews ?? [])].map(({ id, text }) => [id, text]));
    return Object.entries(previous.assignments).map(([id, path]) => ({
      id, topic_path: path, text: texts.get(id) ?? "",
      topic: names.get(path.split(".")[0]) ?? "(sin tópico)", subtopic: path.includes(".") ? names.get(path) ?? "" : "",
    }));
  }, [previous, result]);
  const emptyMessage = {
    no_matches: "La búsqueda no encontró mensajes en el alcance aprobado.",
    no_relevant: "Los mensajes recuperados quedaron fuera del análisis por relevancia.",
    source_error: "TwitterAPI.io devolvió un error y no se pudo completar la descarga.",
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
        {formatNumber(previous ? assignments.length : stats.n_tweets)} mensajes · {formatNumber(topics.length)} tópicos
        {stats.seconds === undefined ? "" : ` · ${formatSeconds(stats.seconds)}`}
      </p>
      {Boolean(result.topic_versions?.length) && (
        <label className="monitor-thread-note">Versión de tópicos <select value={versionId} onChange={(event) => {
          setVersionId(event.target.value);
          setSelectedPath(null);
          setView("topics");
        }}>
          <option value="">Actual</option>
          {result.topic_versions?.map((version, index) => <option key={version.id} value={version.id}>Versión {index + 1}</option>)}
        </select></label>
      )}
      {emptyMessage && <p className="chat-result-notice">{emptyMessage}</p>}
      {result.live_coverage?.partial && stats.status !== "source_error" && (
        <p className="chat-result-notice">{result.live_coverage.provider_error
          ? "TwitterAPI.io devolvió un error. Los resultados cubren solo lo que se pudo descargar."
          : "La descarga tuvo cobertura parcial."}</p>
      )}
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
        {view === "topics" && (!emptyMessage || previous) && (
          <TopicTree topics={topics} selectedPath={selectedPath} onSelectPath={(path) => {
            setSelectedPath(path);
            setView("tweets");
            tweetsButton.current?.focus();
          }} />
        )}
        {view === "tweets" && (
          <>
            <AssignmentTable assignments={assignments} selectedPath={selectedPath} onClearFilter={() => setSelectedPath(null)} />
            {result.coverage && !previous && <MessageReview result={result} />}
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
      {children}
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
