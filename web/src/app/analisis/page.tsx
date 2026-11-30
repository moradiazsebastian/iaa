import type { Metadata } from "next";
import { AnalysisWorkspace } from "@/components/analysis-workspace";

export const metadata: Metadata = { title: "Análisis rápido (legacy) · Foco Social" };

export default function QuickAnalysisPage() {
  return <AnalysisWorkspace />;
}
