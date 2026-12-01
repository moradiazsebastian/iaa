"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { ChartNoAxesCombined, History, Menu, Plus } from "lucide-react";
import { UserMenu } from "@/components/user-menu";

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
  const isQuick = section === "quick";
  const inMonitoring = section === "monitoring";
  const inHistory = section === "history";

  const navigation = (
    <>
      <Link className="nav-link new-session-link" href="/">
        <Plus aria-hidden="true" />Nueva sesión
      </Link>
      <Link className={`nav-link${inHistory ? " is-active" : ""}`} href="/historial" aria-current={inHistory ? "page" : undefined}>
        <History aria-hidden="true" />Historial
      </Link>
      <Link className={`nav-link${isQuick ? " is-active" : ""}`} href="/analisis" aria-current={isQuick ? "page" : undefined}>
        <ChartNoAxesCombined aria-hidden="true" />Análisis rápido (legacy)
      </Link>
    </>
  );

  return (
    <div className={`app-shell${inMonitoring ? " is-chat-shell" : ""}`}>
      <aside className="side-rail" aria-label="Navegación principal">
        <Link className="brand" href="/" aria-label="foco social, inicio">
          <FocoMark />
          <strong>foco social</strong>
        </Link>

        <nav className="side-nav" aria-label="Secciones">{navigation}</nav>
        <details className="mobile-nav">
          <summary aria-label="Menú de navegación"><Menu aria-hidden="true" /></summary>
          <nav aria-label="Secciones">{navigation}</nav>
        </details>

        <div className="rail-bottom">
          <UserMenu />
        </div>
      </aside>

      <main className="dashboard" id="inicio">
        <header className="topbar">
          <div className="breadcrumbs">{!inMonitoring && <><span>Foco Social</span><span aria-hidden="true">/</span></>}<strong>{breadcrumb}</strong></div>
        </header>

        <div className="dashboard-content">{children}</div>
      </main>
    </div>
  );
}
