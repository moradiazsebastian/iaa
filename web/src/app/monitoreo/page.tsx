import type { Metadata } from "next";
import { AppShell } from "@/components/app-shell";
import { StartMonitoring } from "@/components/monitoring-workspace";

export const metadata: Metadata = { title: "Monitoreo · Foco Social" };

export default function MonitoringPage() {
  return (
    <AppShell section="monitoring" breadcrumb="Monitoreo">
      <StartMonitoring />
    </AppShell>
  );
}
