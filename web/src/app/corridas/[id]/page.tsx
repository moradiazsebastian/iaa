import type { Metadata } from "next";
import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { RunDetail } from "@/components/run-detail";

export const metadata: Metadata = {
  title: "Corrida — Foco Social",
};

// El id solo se conoce al pedir la página: con Cache Components, leerlo requiere Suspense
export default function RunPage() {
  return (
    <AppShell breadcrumb="Corrida" section="history">
      <Suspense fallback={<div className="inline-empty">Cargando la corrida…</div>}>
        <RunDetail />
      </Suspense>
    </AppShell>
  );
}
