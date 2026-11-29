"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { ArrowUpRight, CircleAlert, History } from "lucide-react";
import { fetchRuns, historyErrorMessage, runsPath } from "@/lib/api";
import { formatDate, formatNumber, formatUsd, statusLabels } from "@/lib/format";

const PAGE_SIZE = 15;

/** Corridas del equipo, la más reciente primero. */
export function RunHistory() {
  const [mine, setMine] = useState(false);
  const [page, setPage] = useState(0);
  const { data, error, isLoading } = useSWR(runsPath(mine, page * PAGE_SIZE, PAGE_SIZE), fetchRuns, {
    // Si hay corridas en curso, se refresca hasta que terminen
    refreshInterval: (latest) => (latest?.runs.some((r) => r.status === "running") ? 4000 : 0),
  });
  const pageCount = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));

  return (
    <section className="results-card history-card" aria-labelledby="history-title">
      <div className="results-heading">
        <div>
          <p className="section-kicker">EQUIPO</p>
          <h2 id="history-title">Historial de corridas</h2>
        </div>
        <div className="history-filter" role="group" aria-label="Filtrar corridas">
          <button type="button" aria-pressed={!mine} onClick={() => { setMine(false); setPage(0); }}>Todas</button>
          <button type="button" aria-pressed={mine} onClick={() => { setMine(true); setPage(0); }}>Mis corridas</button>
        </div>
      </div>

      {error ? (
        <div className="run-alert" role="alert">
          <CircleAlert aria-hidden="true" />
          <span>{historyErrorMessage(error)}</span>
        </div>
      ) : isLoading || !data ? (
        <div className="inline-empty">Cargando el historial…</div>
      ) : data.runs.length === 0 ? (
        <div className="empty-results history-empty">
          <div className="empty-orbit" aria-hidden="true"><History /></div>
          <h3>{mine ? "Todavía no corriste análisis." : "El equipo todavía no corrió análisis."}</h3>
          <p>Cada análisis que se ejecute desde la web queda guardado acá, con su ejecución paso a paso.</p>
          <Link className="text-link" href="/#nuevo-analisis">Configurar un análisis <span aria-hidden="true">↗</span></Link>
        </div>
      ) : (
        <>
          <div className="table-scroll">
            <table className="assignment-table history-table">
              <caption className="sr-only">Corridas del equipo</caption>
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
                {data.runs.map((run) => (
                  <tr key={run.id}>
                    <td>
                      <Link className="history-theme" href={`/corridas/${run.id}`}>
                        {run.theme} <ArrowUpRight className="link-arrow" aria-hidden="true" />
                      </Link>
                      <span className="tweet-id">
                        {run.method === "kmeans" ? "K-means" : run.method.toUpperCase()} · {run.llm ?? "sin IA"}
                      </span>
                    </td>
                    <td><span className={`status-chip status-${run.status}`}>{statusLabels[run.status] ?? run.status}</span></td>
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
