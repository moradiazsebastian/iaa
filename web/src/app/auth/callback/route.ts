import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";
import { safeNextPath } from "@/lib/auth";
import { supabaseEnv } from "@/lib/supabase/config";

/** Vuelta del login con Google: cambia el código por la sesión y entra a la app. */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const next = safeNextPath(searchParams.get("next"));
  const env = supabaseEnv();
  if (!env || !code) {
    return NextResponse.redirect(new URL("/login?error=sin-codigo", request.url));
  }

  const cookieStore = await cookies();
  const supabase = createServerClient(env.url, env.key, {
    cookies: {
      getAll: () => cookieStore.getAll(),
      setAll: (cookiesToSet) =>
        cookiesToSet.forEach(({ name, value, options }) => cookieStore.set(name, value, options)),
    },
  });
  const { error } = await supabase.auth.exchangeCodeForSession(code);
  if (error) {
    return NextResponse.redirect(new URL("/login?error=callback", request.url));
  }
  // Si el email no está habilitado, proxy.ts lo devuelve a /login con el aviso
  return NextResponse.redirect(new URL(next, request.url));
}
