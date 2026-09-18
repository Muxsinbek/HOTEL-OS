"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { authApi } from "@/lib/api";

export default function LogoutButton({ slug }: { slug: string }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);

  async function logout() {
    setPending(true);
    try {
      await authApi.logout();
    } catch {
      // Сессия уже недействительна (401) — результат тот же: на страницу входа.
    }
    router.replace(`/${slug}/login`);
    router.refresh();
  }

  return (
    <button
      type="button"
      onClick={logout}
      disabled={pending}
      className="self-start rounded-lg border border-neutral-300 px-4 py-2 text-sm disabled:opacity-50"
    >
      {pending ? "Выходим…" : "Выйти"}
    </button>
  );
}
