import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";
import { allowedEmails, isAllowedEmail } from "@/lib/auth";
import { supabaseEnv } from "@/lib/supabase/config";

const PUBLIC_PATHS = ["/login", "/auth"];

/**
 * Antes de cada página: renueva la sesión de Supabase y manda a /login a quien no inició
 * sesión o no está en la lista del equipo. La API (/api/*) verifica el token por su cuenta.
 */
export async function proxy(request: NextRequest) {
  const env = supabaseEnv();
  if (!env) return NextResponse.next(); // sin Supabase (desarrollo local): sin login

  let response = NextResponse.next({ request });
  const supabase = createServerClient(env.url, env.key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (cookiesToSet) => {
        cookiesToSet.forEach(({ name, value }) => request.cookies.set(name, value));
        response = NextResponse.next({ request });
        cookiesToSet.forEach(({ name, value, options }) => response.cookies.set(name, value, options));
      },
    },
  });

  const {
    data: { user },
  } = await supabase.auth.getUser();
  const path = request.nextUrl.pathname;
  const isPublic = PUBLIC_PATHS.some((p) => path === p || path.startsWith(`${p}/`));
  const allowed = isAllowedEmail(user?.email);

  if (!isPublic && (!user || !allowed)) {
    const login = new URL("/login", request.url);
    if (user) {
      // Distingue "la lista no está configurada" de "esta cuenta no está en la lista"
      login.searchParams.set("error", allowedEmails().length ? "no-autorizado" : "sin-lista");
    } else if (path !== "/") {
      login.searchParams.set("next", path);
    }
    return redirectKeepingCookies(login, response);
  }
  if (path === "/login" && user && allowed) {
    return redirectKeepingCookies(new URL("/", request.url), response);
  }
  return response;
}

/** Redirige conservando las cookies de sesión que Supabase acaba de renovar. */
function redirectKeepingCookies(url: URL, from: NextResponse) {
  const redirect = NextResponse.redirect(url);
  from.cookies.getAll().forEach((cookie) => redirect.cookies.set(cookie));
  return redirect;
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|icon.svg|favicon.ico).*)"],
};
