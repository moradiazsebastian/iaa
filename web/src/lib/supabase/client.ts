import { createBrowserClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";
import { supabaseEnv } from "@/lib/supabase/config";

let client: SupabaseClient | null | undefined;

/** Cliente de Supabase para el navegador (sesión en cookies). Null si no hay Supabase. */
export function getBrowserSupabase(): SupabaseClient | null {
  if (client === undefined) {
    const env = supabaseEnv();
    client = env ? createBrowserClient(env.url, env.key) : null;
  }
  return client;
}
