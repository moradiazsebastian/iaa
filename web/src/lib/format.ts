const integerFormatter = new Intl.NumberFormat("es-AR");
const percentFormatter = new Intl.NumberFormat("es-AR", {
  style: "percent",
  maximumFractionDigits: 1,
});
const decimalFormatter = new Intl.NumberFormat("es-AR", {
  maximumFractionDigits: 2,
});

export function formatNumber(value: number | undefined): string {
  return integerFormatter.format(value ?? 0);
}

export function formatPercent(value: number | undefined): string {
  return percentFormatter.format(value ?? 0);
}

export function formatScore(value: number | undefined): string {
  return value === undefined ? "—" : decimalFormatter.format(value);
}

const dateFormatter = new Intl.DateTimeFormat("es-AR", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const usdFormatter = new Intl.NumberFormat("es-AR", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});

export function formatDate(iso: string | null | undefined): string {
  return iso ? dateFormatter.format(new Date(iso)) : "—";
}

export function formatUsd(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : usdFormatter.format(value);
}

export function formatMs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${decimalFormatter.format(ms / 1000)} s`;
}

export const statusLabels: Record<string, string> = {
  queued: "En cola",
  running: "En curso",
  succeeded: "Completada",
  degraded: "Con presupuesto agotado",
  failed: "Falló",
  cancelled: "Cancelada",
  incompleta: "En curso",
};

export function formatSeconds(value: number | undefined): string {
  if (value === undefined || !Number.isFinite(value)) return "—";
  if (value < 60) return `${decimalFormatter.format(value)} s`;
  const minutes = Math.floor(value / 60);
  const seconds = Math.round(value % 60);
  return `${minutes} min ${seconds} s`;
}
