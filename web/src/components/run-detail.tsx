"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import useSWR from "swr";
import { ArrowLeft, CircleAlert, Trash2 } from "lucide-react";
import { ResultsPanel, type ResultsView } from "@/components/results-panel";
import { TraceView } from "@/components/trace-view";
import { cancelRun, deleteRun, fetchRun, historyErrorMessage } from "@/lib/api";
import { formatDate, formatUsd, statusLabels } from "@/lib/format";
import { getBrowserSupabase } from "@/lib/supabase/client";
import type { AnalysisResult, RunDetail as RunDetailData, RunStats } from "@/lib/types";

/** Una corrida guardada: resultados, calidad y ejecución paso a paso. */
export function RunDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: run, error, isLoading, mutate } = useSWR(`/api/runs/${encodeURIComponent(id)}`, fetchRun, {
    refreshInterval: (latest) => (latest?.status === "running" || latest?.status === "queued" ? 3000 : 0),
  });
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<ResultsView>("topics");
  const [sessionEmail, setSessionEmail] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useEffect(() => {
    void getBrowserSupabase()?.auth.getUser().then(({ data }) => setSessionEmail(data.user?.email ?? null));
  }, []);

  if (error) {
    return (
      <div className="run-alert" role="alert">
        <CircleAlert aria-hidden="true" />
        <span>{historyErrorMessage(error)}</span>
        <Link className="text-link" href="/historial">Volver al historial</Link>
      </div>
    );
  }
  if (isLoading || !run) return <div className="inline-empty">Cargando la corrida…</div>;

  const canDelete = !!run.user_email && run.user_email === sessionEmail;
  const active = run.status === "queued" || run.status === "running";
  const canCancel = active && run.background && (!run.user_email || canDelete);

  async function handleCancel() {
    setIsCancelling(true);
    setDeleteError(null);
    try {
      await cancelRun(id);
      await mutate();
    } catch (failure) {
      setDeleteError(historyErrorMessage(failure));
      void mutate();
    } finally {
      setIsCancelling(false);
    }
  }

  async function handleDelete() {
    setIsDeleting(true);
    setDeleteError(null);
    try {
      await deleteRun(run!.id);
      router.replace("/historial");
    } catch (deleteFailure) {
      setDeleteError(historyErrorMessage(deleteFailure));
      setIsDeleting(false);
      setConfirmDelete(false);
    }
  }

  return (
    <>
      <div className="run-header">
        <Link className="text-link back-link" href="/historial"><ArrowLeft aria-hidden="true" /> Historial</Link>
        <div className="run-header-meta">
          <span className={`status-chip status-${run.status}`}>{statusLabels[run.status] ?? run.status}</span>
          <span>{run.user_email ?? "Sin autor"}</span>
          <span>{formatDate(run.created_at)}</span>
          <span>Costo {formatUsd(run.cost_usd)}</span>
        </div>
        {canCancel && (
          <button className="secondary-button" type="button" disabled={isCancelling} onClick={() => void handleCancel()}>
            {isCancelling ? "Cancelando…" : "Cancelar corrida"}
          </button>
        )}
        {canDelete && !(active && run.background) && (
          confirmDelete ? (
            <div className="delete-confirm" role="group" aria-label="Confirmar borrado">
              <span>¿Borrar esta corrida y su ejecución?</span>
              <button className="secondary-button danger-button" type="button" onClick={handleDelete} disabled={isDeleting}>
                {isDeleting ? "Borrando…" : "Borrar"}
              </button>
              <button className="secondary-button" type="button" onClick={() => setConfirmDelete(false)} disabled={isDeleting}>Cancelar</button>
            </div>
          ) : (
            <button className="secondary-button" type="button" onClick={() => setConfirmDelete(true)}>
              <Trash2 aria-hidden="true" /> Borrar
            </button>
          )
        )}
      </div>

      {deleteError && (
        <div className="run-alert" role="alert"><CircleAlert aria-hidden="true" /><span>{deleteError}</span></div>
      )}
      {run.error && (
        <div className="run-alert" role="alert"><CircleAlert aria-hidden="true" /><span>{run.error}</span></div>
      )}

      {run.status === "succeeded" || run.status === "degraded" ? (
        <ResultsPanel
          result={toAnalysisResult(run)}
          isRunning={false}
          executionRunId={run.id}
          selectedPath={selectedPath}
          activeView={activeView}
          datasetHasLabels={!!run.metrics}
          onSelectPath={(path) => {
            setSelectedPath((current) => (current === path ? null : path));
            setActiveView("messages");
          }}
          onChangeView={setActiveView}
          onClearFilter={() => setSelectedPath(null)}
        />
      ) : (
        // En curso o fallida: no hay resultados, pero sí la ejecución hasta donde llegó
        <section className="results-card" aria-labelledby="execution-title">
          <div className="results-heading">
            <div>
              <p className="section-kicker">{run.status === "queued" ? "EN COLA" : run.status === "running" ? "EN CURSO" : "EJECUCIÓN"}</p>
              <h2 id="execution-title">{run.theme}</h2>
            </div>
          </div>
          {run.status === "queued"
            ? <p className="inline-empty" role="status">La corrida comenzará cuando haya un worker disponible.</p>
            : <TraceView runId={run.id} active={active} />}
        </section>
      )}
    </>
  );
}

function toAnalysisResult(run: RunDetailData): AnalysisResult {
  return {
    run_id: run.id,
    theme: run.theme,
    method: run.method,
    llm: run.llm,
    keywords: run.keywords,
    keyword_plan: run.keyword_plan,
    stats: { seconds: 0, n_tweets: 0, llm_calls: 0, llm_cache_hits: 0, ...run.stats } as RunStats,
    topics: run.topics,
    assignments: run.assignments,
    metrics: run.metrics,
  };
}
