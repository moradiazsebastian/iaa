"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import useSWR from "swr";
import { ArrowDownRight, History, Menu, Plus, RotateCw } from "lucide-react";
import { UserMenu } from "@/components/user-menu";
import { fetchAnalysisOptions } from "@/lib/api";

const optionsConfig = { revalidateOnFocus: false, shouldRetryOnError: false };

interface AppShellProps {
  breadcrumb: string;
  /** Sección marcada en la barra lateral (la indica cada página). */
  section: "quick" | "monitoring" | "history";
  children: ReactNode;
}

export function FocoMark() {
  return <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>;
}

/** Barra lateral y superior compartidas por todas las páginas de la app. */
export function AppShell({ breadcrumb, section, children }: AppShellProps) {
  const { data: options, error, isLoading, mutate } = useSWR("/api/options", fetchAnalysisOptions, optionsConfig);
  const isQuick = section === "quick";
  const inMonitoring = section === "monitoring";
  const inHistory = section === "history";

  const statusLabel = isLoading
    ? "Conectando con la API"
    : options
      ? inMonitoring ? "API activa" : `API activa · ${options.dataset}`
      : "API sin conexión";

  const navigation = (
    <>
      <Link className={`nav-link${inMonitoring ? " chat-new-link" : ""}`} href="/">
        <Plus aria-hidden="true" />Nueva sesión
      </Link>
      <Link className={`nav-link${inHistory ? " is-active" : ""}`} href="/historial" aria-current={inHistory ? "page" : undefined}>
        <History aria-hidden="true" />Historial
      </Link>
      <Link className={`nav-link${isQuick ? " is-active" : ""}`} href="/analisis" aria-current={isQuick ? "page" : undefined}>
        <span className="nav-mark" aria-hidden="true" />Análisis rápido
      </Link>
      {!inMonitoring && <Link className="nav-link" href="/analisis#metodologia"><ArrowDownRight aria-hidden="true" />Cómo funciona</Link>}
    </>
  );

  return (
    <div className={`app-shell${inMonitoring ? " is-chat-shell" : ""}`}>
      <aside className="side-rail" aria-label="Navegación principal">
        <Link className="brand" href="/" aria-label="Foco Social, inicio">
          <FocoMark />
          <strong>Foco Social</strong>
        </Link>

        <nav className={`side-nav${inMonitoring ? " chat-desktop-nav" : ""}`}>{navigation}</nav>
        {inMonitoring && (
          <details className="chat-mobile-nav">
            <summary aria-label="Menú de navegación"><Menu aria-hidden="true" /></summary>
            <nav aria-label="Menú">{navigation}</nav>
          </details>
        )}

        <div className="rail-bottom">
          {!inMonitoring && <div className="dataset-card">
            <span className="dataset-indicator" aria-hidden="true" />
            <div>
              <span className="rail-label">FUENTE ACTUAL</span>
              <strong>{options?.dataset ?? "Dataset de muestra"}</strong>
              <small>{options?.dataset_has_labels ? "Con etiquetas de referencia" : "Mensajes disponibles para análisis"}</small>
            </div>
          </div>}
          <UserMenu />
        </div>
      </aside>

      <main className="dashboard" id="inicio">
        <header className="topbar">
          <div className="breadcrumbs">{!inMonitoring && <><span>Foco Social</span><span aria-hidden="true">/</span></>}<strong>{breadcrumb}</strong></div>
          <div className="topbar-actions">
            <div className={`connection-status${options ? " is-connected" : error ? " is-disconnected" : ""}`} role="status" aria-live="polite">
              <span className="connection-dot" aria-hidden="true" />{statusLabel}
            </div>
            {error && (
              <button className="icon-button" type="button" onClick={() => void mutate()} aria-label="Reintentar conexión con la API">
                <RotateCw aria-hidden="true" />
              </button>
            )}
          </div>
        </header>

        <div className="dashboard-content">{children}</div>
      </main>
    </div>
  );
}
