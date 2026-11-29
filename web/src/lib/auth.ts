/**
 * Emails habilitados (ALLOWED_EMAILS, separados por coma). Solo se lee en el servidor:
 * la lista no llega al navegador. Sin lista no entra nadie, igual que en la API.
 */
export function allowedEmails(): string[] {
  return (process.env.ALLOWED_EMAILS ?? "")
    .split(/[,;\s]+/)
    .map((value) => value.replace(/^["']+|["']+$/g, "").trim().toLowerCase())
    .filter(Boolean);
}

export function isAllowedEmail(email: string | null | undefined): boolean {
  return !!email && allowedEmails().includes(email.toLowerCase());
}

/** Destino seguro después del login: solo rutas internas. */
export function safeNextPath(next: string | null | undefined): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}
