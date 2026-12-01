"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { LogOut } from "lucide-react";
import { getBrowserSupabase } from "@/lib/supabase/client";

/** Email de la sesión y botón para salir. No se muestra si el login no está activo. */
export function UserMenu() {
  const supabase = getBrowserSupabase();
  const router = useRouter();
  const [email, setEmail] = useState<string | null>(null);

  useEffect(() => {
    void supabase?.auth.getUser().then(({ data }) => setEmail(data.user?.email ?? null));
  }, [supabase]);

  if (!supabase || !email) return null;

  async function signOut() {
    await supabase?.auth.signOut();
    router.replace("/login");
  }

  return (
    <div className="user-menu">
      <div>
        <span className="rail-label">SESIÓN</span>
        <strong title={email}>{email}</strong>
      </div>
      <button className="icon-button rail-icon-button" type="button" onClick={signOut} aria-label="Cerrar sesión">
        <LogOut aria-hidden="true" />
      </button>
    </div>
  );
}
