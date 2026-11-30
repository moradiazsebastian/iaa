import type { Metadata } from "next";
import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { MonitoringWorkspace } from "@/components/monitoring-workspace";

export const metadata: Metadata = { title: "Chat · Foco Social" };

export default function MonitoringSessionPage() {
  return (
    <AppShell section="monitoring" breadcrumb="Chat">
      <Suspense fallback={<p role="status">Cargando sesión…</p>}>
        <MonitoringWorkspace />
      </Suspense>
    </AppShell>
  );
}
