"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import useSWR from "swr";
import { Activity, ArrowUpRight, CircleAlert } from "lucide-react";
import { AnalysisForm } from "@/components/analysis-form";
import { AppShell } from "@/components/app-shell";
import { ResultsPanel, type ResultsView } from "@/components/results-panel";
import { createAnalysis, errorMessage, fetchAnalysisOptions, newRunId } from "@/lib/api";
import type { AnalysisRequest, AnalysisResult } from "@/lib/types";

export function AnalysisWorkspace() {
  const router = useRouter();
  const { data: options, error: optionsError, mutate: refreshOptions } = useSWR(
    "/api/options",
    fetchAnalysisOptions,
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<ResultsView>("topics");
  const isRunning = runningId !== null;
  const historyAvailable = options?.history_available ?? false;

  async function handleAnalysis(request: AnalysisRequest) {
    // El id se genera acá para seguir la traza mientras la corrida avanza
    const runId = newRunId();
    setRunningId(runId);
    setRunError(null);
    setSelectedPath(null);

    try {
      const nextResult = await createAnalysis({ ...request, run_id: runId });
      if ("status" in nextResult) {
        router.push(`/corridas/${encodeURIComponent(nextResult.run_id)}`);
        return;
      }
      setResult(nextResult);
      setActiveView("topics");
    } catch (error) {
      setRunError(errorMessage(error));
    } finally {
      setRunningId(null);
    }
  }

  return (
    <AppShell breadcrumb="Análisis rápido (legacy)" section="quick">
      <section className="hero-copy">
        <div className="hero-kicker"><span /> LABORATORIO DE CONVERSACIÓN</div>
        <h1>Encontrá las historias<br className="desktop-break" /> detrás del <em>ruido.</em></h1>
        <p>Explorá mensajes, descubrí temas y entendé qué conversaciones están marcando el pulso.</p>
      </section>

      {optionsError && (
        <div className="connection-alert" role="alert">
          <CircleAlert aria-hidden="true" />
          <div><strong>No pudimos conectar con la API.</strong><span>El formulario está listo; los resultados aparecerán cuando el servicio vuelva a responder.</span></div>
          <button type="button" onClick={() => void refreshOptions()}>Reintentar</button>
        </div>
      )}

      {runError && (
        <div className="run-alert" role="alert">
          <CircleAlert aria-hidden="true" />
          <span>{runError}</span>
          <button className="icon-button" type="button" onClick={() => setRunError(null)} aria-label="Cerrar mensaje"><span aria-hidden="true">×</span></button>
        </div>
      )}

      {result?.run_id && historyAvailable && !isRunning && (
        <div className="saved-note" role="status">
          <span>Corrida guardada en el historial del equipo.</span>
          <Link className="text-link" href={`/corridas/${result.run_id}`}>
            Ver detalle y ejecución <ArrowUpRight className="link-arrow" aria-hidden="true" />
          </Link>
        </div>
      )}

      <div className="workspace-grid">
        <AnalysisForm options={options} isRunning={isRunning} onSubmit={handleAnalysis} />
        <ResultsPanel
          result={result}
          isRunning={isRunning}
          liveRunId={historyAvailable ? runningId : null}
          executionRunId={historyAvailable ? result?.run_id ?? null : null}
          selectedPath={selectedPath}
          activeView={activeView}
          datasetHasLabels={options?.dataset_has_labels ?? false}
          onSelectPath={(path) => {
            setSelectedPath((current) => current === path ? null : path);
            setActiveView("messages");
          }}
          onChangeView={setActiveView}
          onClearFilter={() => setSelectedPath(null)}
        />
      </div>

      <section className="methodology-strip" id="metodologia" aria-labelledby="methodology-title">
        <div className="methodology-icon" aria-hidden="true"><Activity /></div>
        <div>
          <p className="section-kicker">MÉTODO</p>
          <h2 id="methodology-title">De una pregunta a un mapa de conversación.</h2>
          <p>Foco Social recupera mensajes del dataset, los agrupa en temas y subtemas, y estima cuánto representa cada conversación.</p>
        </div>
        <div className="method-steps" aria-label="Pasos del análisis">
          <span><b>01</b> Buscar</span><span><b>02</b> Agrupar</span><span><b>03</b> Interpretar</span>
        </div>
      </section>

      <footer className="page-footer">
        <span>FOCO SOCIAL · HERRAMIENTA DE INVESTIGACIÓN</span>
        <span>Los análisis se ejecutan sobre la fuente configurada en el servidor.</span>
      </footer>
    </AppShell>
  );
}
