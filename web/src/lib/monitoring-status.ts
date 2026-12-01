import type { ExecutionStep, MonitoringSession } from "./monitoring";

export type MonitoringAction = "planning" | "running" | "saving" | "replying" | null;

type SessionStatus = Pick<MonitoringSession, "status" | "execution_step">;

const executionLabels: Record<ExecutionStep, string> = {
  queued: "Esperando que se libere el worker de BERTopic…",
  queued_grouping: "Esperando que se libere el worker de BERTopic…",
  queued_explorer: "Esperando el worker de BERTopic Explorer…",
  exploring_topics: "Explorando la muestra para descubrir tópicos…",
  grouped: "Preparando los nombres de los tópicos…",
  labeling: "Nombrando los tópicos…",
  preparing_search: "Preparando el plan de búsqueda…",
  exploring_x: "Explorando una muestra de X…",
  downloading: "Descargando mensajes de la fuente…",
  classifying: "Clasificando los mensajes recuperados…",
  grouping: "Agrupando los mensajes por tópico…",
  reviewing: "Revisando los resultados y la cobertura…",
  splitting: "Dividiendo el tópico en subtemas…",
  reclassifying: "Reclasificando los mensajes guardados…",
};

const stateLabels: Record<MonitoringSession["status"], string | null> = {
  draft: "Por iniciar",
  planning: "Preparando el plan…",
  awaiting_approval: "Esperando aprobación",
  running: "Ejecutando el plan aprobado…",
  completed: null,
  rejected: "Plan rechazado",
  failed: "Sesión interrumpida",
};

export function monitoringRefreshInterval(session: SessionStatus | undefined, action: MonitoringAction): number {
  return action === "planning" || action === "running" || action === "replying" ||
    session?.status === "running" || session?.status === "planning" ? 1500 : 0;
}

export function monitoringStatus(session: SessionStatus | undefined, action: MonitoringAction, loadFailed: boolean) {
  const status = session?.status;
  const step = session?.execution_step;
  const isServerActive = status === "running" || status === "planning";
  if (isServerActive && step && Object.hasOwn(executionLabels, step)) {
    return { label: executionLabels[step], busy: true };
  }
  if (action === "saving") return { label: "Guardando…", busy: true };
  if (status === "running") return { label: stateLabels.running, busy: true };
  if (action === "replying") return { label: "Foco Social está respondiendo…", busy: true };
  if (action === "running") return { label: "Iniciando la ejecución…", busy: true };
  if (action === "planning" || status === "planning") return { label: stateLabels.planning, busy: true };
  if (status) return { label: stateLabels[status], busy: false };
  return { label: loadFailed ? "Sesión no disponible" : "Cargando sesión…", busy: !loadFailed };
}
