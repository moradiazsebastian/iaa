import type { Metadata } from "next";
import { Suspense } from "react";
import { LoginPanel } from "@/components/login-panel";

export const metadata: Metadata = {
  title: "Ingresar — Foco Social",
};

export default function LoginPage() {
  return (
    <main className="login-shell">
      <Suspense>
        <LoginPanel />
      </Suspense>
    </main>
  );
}
