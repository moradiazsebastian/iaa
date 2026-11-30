"use client";

import { useRef, useState, type FormEvent } from "react";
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
  createSession, resolveProposal, sendSituation, sessionPath,
  type MonitoringSession, type PilotResult,
} from "@/lib/monitoring";

function monitoringError(error: unknown) {
  if (error instanceof ApiError && error.status === 422) return "Revisá los datos ingresados.";
  return historyErrorMessage(error);
}

function Alert({ message }: { message: string }) {
  return <p className="run-alert" role="alert"><CircleAlert aria-hidden="true" />{message}</p>;
}

export function StartMonitoring() {
  const router = useRouter();
  const { data: options, error: optionsError, mutate } = useSWR("/api/options", fetchAnalysisOptions, {
    shouldRetryOnError: false,
  });
  const [choice, setChoice] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [resumeSession, setResumeSession] = useState<string | null>(null);
  const locked = useRef(false);
  const useLlm = Boolean(options?.llm_available && (choice ?? true));

  async function start(content: string, keywords: string[] | null) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError("");
    let session: MonitoringSession;
    try {
      session = await createSession(useLlm);
    } catch (error) {
      setError(monitoringError(error));
      setBusy(false);
      locked.current = false;
      return;
    }
    try {
      await sendSituation(session.id, content, keywords);
      router.push(`/monitoreo/${encodeURIComponent(session.id)}`);
    } catch (error) {
      setError(monitoringError(error));
      setResumeSession(session.id);
      setBusy(false);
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
        </section>
      )}
      {session?.result && <MonitoringResults result={session.result} />}
    </div>
  );
}

function MonitoringResults({ result }: { result: PilotResult }) {
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const { stats, topics, assignments, trace } = result;
  return (
    <section className="results-card monitor-results" aria-labelledby="monitor-results-title">
      <h2 id="monitor-results-title">Resultados del piloto</h2>
      {stats.status === "no_matches" ? (
        <div className="inline-empty">La búsqueda no encontró mensajes. Podés empezar otra sesión con términos distintos.</div>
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
