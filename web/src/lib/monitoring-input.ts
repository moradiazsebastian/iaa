import type { PilotScope } from "@/lib/monitoring";

export function splitKeywords(value: string): string[] {
  return [...new Set(value.split(/[,\n]/).map((word) => word.trim()).filter(Boolean))];
}

export function validKeywords(keywords: string[]): boolean {
  return keywords.length >= 1 && keywords.length <= 20 && keywords.every((word) => word.length <= 100);
}

export function effectiveSearchLabels({ source, keywords, live_clauses }: Pick<PilotScope, "source" | "keywords" | "live_clauses">): string[] {
  if (source !== "twitterapi") return keywords;
  const alternatives = live_clauses?.length
    ? live_clauses
    : keywords.map((term) => ({ mode: "phrase" as const, terms: [term] }));
  const labels = alternatives.map(({ mode, terms }) => {
    const text = terms.join(" ");
    return mode === "phrase"
      ? `"${text.replace(/["\\]/g, " ").replace(/\s+/g, " ").trim()}"`
      : text.replace(/\s+/g, " ").trim();
  });
  return [...new Set(labels)];
}

export function localDateTime(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

export function editedDateTime(value: string, original: string | null): string | null {
  if (value === localDateTime(original)) return original;
  return value ? new Date(value).toISOString() : null;
}
