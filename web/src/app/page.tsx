import { AppShell } from "@/components/app-shell";
import { StartMonitoring } from "@/components/monitoring-workspace";

export default function Home() {
  return (
    <AppShell section="monitoring" breadcrumb="Chat">
      <StartMonitoring />
    </AppShell>
  );
}
