"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { CircleAlert } from "lucide-react";
import { getBrowserSupabase } from "@/lib/supabase/client";

const errors: Record<string, string> = {
  "no-autorizado":
    "Esa cuenta no está habilitada para Foco Social. Ingresá con el email que registró el equipo.",
  "sin-lista":
    "El servidor no tiene configurada la lista de emails habilitados (ALLOWED_EMAILS). Avisale a quien administra el proyecto.",
  callback: "No pudimos completar el ingreso con Google. Intentá de nuevo.",
  "sin-codigo": "El ingreso con Google se interrumpió. Intentá de nuevo.",
};

export function LoginPanel() {
  const params = useSearchParams();
  const error = params.get("error");
  const next = params.get("next") ?? "/";
  const supabase = getBrowserSupabase();
  const [isRedirecting, setIsRedirecting] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [rejectedEmail, setRejectedEmail] = useState<string | null>(null);

  useEffect(() => {
    if (!supabase || (error !== "no-autorizado" && error !== "sin-lista")) return;
    // Se muestra con qué cuenta se ingresó y se cierra su sesión para poder elegir otra
    void supabase.auth.getUser().then(({ data }) => {
      setRejectedEmail(data.user?.email ?? null);
      return supabase.auth.signOut();
    });
  }, [error, supabase]);

  async function signIn() {
    if (!supabase) return;
    setIsRedirecting(true);
    setLoginError(null);
    const redirectTo = `${window.location.origin}/auth/callback?next=${encodeURIComponent(next)}`;
    const { error: oauthError } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo, queryParams: { prompt: "select_account" } },
    });
    if (oauthError) {
      setIsRedirecting(false);
      setLoginError("No pudimos conectar con Google. Intentá de nuevo.");
    }
  }

  const message = loginError ?? (error ? errors[error] : null);

  return (
    <section className="login-card" aria-labelledby="login-title">
      <span className="brand-mark login-mark" aria-hidden="true"><i /><i /><i /></span>
      <p className="section-kicker">FOCO SOCIAL · EQUIPO 7</p>
      <h1 id="login-title">Ingresá para analizar conversaciones</h1>
      <p className="login-copy">El acceso es solo para el equipo del proyecto.</p>

      {message && (
        <div className="run-alert" role="alert">
          <CircleAlert aria-hidden="true" />
          <span>
            {message}
            {rejectedEmail && <> Ingresaste como <strong>{rejectedEmail}</strong>.</>}
          </span>
        </div>
      )}

      {supabase ? (
        <button className="primary-button google-button" type="button" onClick={signIn} disabled={isRedirecting}>
          <svg viewBox="0 0 18 18" aria-hidden="true" className="google-logo">
            <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z" />
            <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z" />
            <path fill="#FBBC05" d="M3.97 10.72A5.4 5.4 0 0 1 3.68 9c0-.6.1-1.18.29-1.72V4.95H.96A9 9 0 0 0 0 9c0 1.45.35 2.83.96 4.05l3.01-2.33z" />
            <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z" />
          </svg>
          <span>{isRedirecting ? "Abriendo Google…" : "Ingresar con Google"}</span>
        </button>
      ) : (
        <p className="form-error" role="alert">
          El login no está configurado: faltan NEXT_PUBLIC_SUPABASE_URL y la clave pública de Supabase.
        </p>
      )}
    </section>
  );
}
