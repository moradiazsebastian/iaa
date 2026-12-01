import { getBrowserSupabase } from "@/lib/supabase/client";
import { readEvents } from "@/lib/event-stream";
import type {
  AnalysisOptions,
  AnalysisRequest,
  AnalysisResult,
  HistoryPage,
  RunDetail,
  RunList,
  QueuedRun,
  Trace,
} from "@/lib/types";

const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/+$/, "") ?? "";

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Token de la sesión de Supabase para la API (que lo verifica en cada pedido). */
async function authHeaders(): Promise<Record<string, string>> {
  const supabase = getBrowserSupabase();
  if (!supabase) return {};
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function apiFetch(path: string, init?: RequestInit) {
  return fetch(`${apiBaseUrl}${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(await authHeaders()),
      ...init?.headers,
    },
  });
}

async function responseJson<T>(response: Response): Promise<T> {
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? String(payload.detail)
        : "No se pudo completar la solicitud.";
    throw new ApiError(detail, response.status);
  }

  return payload as T;
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  return responseJson<T>(await apiFetch(path, init));
}

export async function requestSessionStream<T>(
  path: string, payload: unknown, reload: () => Promise<T>, onText: (text: string) => void,
): Promise<T> {
  const response = await apiFetch(path, {
    method: "POST", body: JSON.stringify(payload), headers: { Accept: "text/event-stream" },
  });
  if (!response.ok || !response.headers.get("content-type")?.includes("text/event-stream")) {
    return responseJson<T>(response);
  }
  if (!response.body) throw new Error("Se interrumpió el flujo.");
  for await (const event of readEvents(response.body)) {
    if (event.name === "text_delta" && typeof event.data === "string") onText(event.data);
    if (event.name === "final") return reload();
    if (event.name === "error") {
      const error = event.data as { detail: string; status: number };
      throw new ApiError(error.detail, error.status);
    }
  }
  throw new Error("Se interrumpió el flujo.");
}

export const fetchAnalysisOptions = (path: string) => requestJson<AnalysisOptions>(path);

export const createAnalysis = (request: AnalysisRequest) =>
  requestJson<AnalysisResult | QueuedRun>("/api/runs", {
    method: "POST",
    body: JSON.stringify(request),
  });

/** Id de una corrida nueva: lo genera la web para seguir la traza mientras corre. */
export function newRunId(): string {
  return crypto.randomUUID().replaceAll("-", "");
}

// --- Historial (SWR usa la ruta como clave y como argumento) ------------------

export const runsPath = (mine: boolean, offset: number, limit = 15) =>
  `/api/runs?limit=${limit}&offset=${offset}${mine ? "&mine=true" : ""}`;

export const fetchRuns = (path: string) => requestJson<RunList>(path);
export const historyPath = (mine: boolean, offset: number, limit = 15) =>
  `/api/history?limit=${limit}&offset=${offset}${mine ? "&mine=true" : ""}`;
export const fetchHistory = (path: string) => requestJson<HistoryPage>(path);
export const fetchRun = (path: string) => requestJson<RunDetail>(path);
export const fetchTrace = (path: string) => requestJson<Trace>(path);
export const cancelRun = (id: string) =>
  requestJson<QueuedRun>(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" });

export async function deleteRun(id: string): Promise<void> {
  const response = await fetch(`${apiBaseUrl}/api/runs/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: await authHeaders(),
  });
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null);
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? String(payload.detail)
        : "No se pudo borrar la corrida.";
    throw new ApiError(detail, response.status);
  }
}

/** Mensaje para errores al leer el historial (el detalle de la API ya está en español). */
export function historyErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Tu sesión venció. Recargá la página para volver a ingresar.";
    return error.message;
  }
  return "No pudimos conectar con la API. Revisá el servicio e intentá de nuevo.";
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Tu sesión venció. Recargá la página para volver a ingresar.";
    if (error.status === 403) return error.message;
    if (error.status === 400) return "Ese método no está disponible en este entorno.";
    if (error.status === 404) return "No encontramos mensajes para esa temática y esas palabras clave.";
    if (error.status === 422) return "Revisá los valores: alguno está fuera del rango permitido.";
    if (error.status === 503) return error.message;
    return error.message;
  }

  if (error instanceof Error && error.message) {
    return "No pudimos conectar con la API. Revisá el servicio e intentá de nuevo.";
  }

  return "Ocurrió un error inesperado. Intentá de nuevo.";
}
