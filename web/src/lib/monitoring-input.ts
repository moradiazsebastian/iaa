export function splitKeywords(value: string): string[] {
  return [...new Set(value.split(/[,\n]/).map((word) => word.trim()).filter(Boolean))];
}

export function validKeywords(keywords: string[]): boolean {
  return keywords.length >= 1 && keywords.length <= 20 && keywords.every((word) => word.length <= 100);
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
