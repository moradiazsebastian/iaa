"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { ArrowUpRight, CircleAlert, History } from "lucide-react";
import { fetchHistory, historyErrorMessage, historyPath } from "@/lib/api";
import { formatDate, formatNumber, formatUsd, statusLabels } from "@/lib/format";

const PAGE_SIZE = 15;

const historyStatusLabels: Record<string, string> = {
  ...statusLabels,
  draft: "Por iniciar",
  planning: "Preparando plan",
  awaiting_approval: "Esperando aprobación",
  completed: "Completada",
  rejected: "Rechazada",
};

export function RunHistory() {
  const [mine, setMine] = useState(false);
  const [page, setPage] = useState(0);
  const { data, error, isLoading } = useSWR(historyPath(mine, page * PAGE_SIZE, PAGE_SIZE), fetchHistory, {
    refreshInterval: (latest) => (latest?.entries.some((r) => ["queued", "running", "planning"].includes(r.status)) ? 4000 : 0),
  });
  const pageCount = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));

  return (
    <section className="results-card history-card" aria-labelledby="history-title">
      <div className="results-heading">
        <div>
          <h2 id="history-title">Historial de actividad</h2>
          <p className="history-description">Tus sesiones de chat y los análisis rápidos del equipo.</p>
        </div>
        <div className="history-filter" role="group" aria-label="Filtrar actividad">
          <button type="button" aria-pressed={!mine} onClick={() => { setMine(false); setPage(0); }}>Todas</button>
          <button type="button" aria-pressed={mine} onClick={() => { setMine(true); setPage(0); }}>Mi actividad</button>
        </div>
      </div>

      {error ? (
        <div className="run-alert" role="alert">
          <CircleAlert aria-hidden="true" />
          <span>{historyErrorMessage(error)}</span>
        </div>
      ) : isLoading || !data ? (
        <div className="inline-empty">Cargando el historial…</div>
      ) : data.entries.length === 0 ? (
        <div className="empty-results history-empty">
          <div className="empty-orbit" aria-hidden="true"><History /></div>
          <h3>Todavía no hay actividad.</h3>
          <p>Las sesiones del chat y los análisis rápidos que guardes van a aparecer acá.</p>
          <Link className="text-link" href="/">Empezar una conversación <span aria-hidden="true">↗</span></Link>
        </div>
      ) : (
        <>
          <div className="table-scroll">
            <table className="assignment-table history-table">
              <caption className="sr-only">Sesiones de chat y análisis rápidos</caption>
              <thead>
                <tr>
                  <th scope="col">Temática</th>
                  <th scope="col">Estado</th>
                  <th scope="col">Autor</th>
                  <th scope="col">Fecha</th>
                  <th scope="col" className="numeric">Mensajes</th>
                  <th scope="col" className="numeric">Costo</th>
                </tr>
              </thead>
              <tbody>
                {data.entries.map((run) => (
                  <tr key={`${run.kind}-${run.id}`}>
                    <td>
                      <Link className="history-theme" href={`/${run.kind === "session" ? "monitoreo" : "corridas"}/${encodeURIComponent(run.id)}`}>
                        {run.theme} <ArrowUpRight className="link-arrow" aria-hidden="true" />
                      </Link>
                      <span className="tweet-id">
                        {run.kind === "session" ? "Sesión de chat" : (
                          `Análisis rápido · ${run.method === "kmeans" ? "K-means" : run.method?.toUpperCase() ?? ""} · ${run.llm ?? "sin IA"}`
                        )}
                      </span>
                    </td>
                    <td><span className={`status-chip status-${run.status}`}>{historyStatusLabels[run.status] ?? run.status}</span></td>
                    <td><span className="table-subtopic">{run.user_email ?? "—"}</span></td>
                    <td><span className="table-subtopic">{formatDate(run.created_at)}</span></td>
                    <td className="numeric">{run.n_tweets === null ? "—" : formatNumber(run.n_tweets)}</td>
                    <td className="numeric">{formatUsd(run.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.total > PAGE_SIZE && (
            <div className="pagination-controls">
              <button type="button" className="secondary-button" onClick={() => setPage(page - 1)} disabled={page === 0}>Anterior</button>
              <span>Página {page + 1} de {pageCount}</span>
              <button type="button" className="secondary-button" onClick={() => setPage(page + 1)} disabled={page >= pageCount - 1}>Siguiente</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
