import type { Metadata } from "next";
import { AppShell } from "@/components/app-shell";
import { RunHistory } from "@/components/run-history";

export const metadata: Metadata = {
  title: "Historial — Foco Social",
};

export default function HistoryPage() {
  return (
    <AppShell breadcrumb="Historial" section="history">
      <RunHistory />
    </AppShell>
  );
}
