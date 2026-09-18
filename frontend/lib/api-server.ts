// Серверная обёртка (Server Components): ходит в API напрямую по сети Docker
// и пробрасывает cookie сессии из входящего запроса браузера.
import { cookies } from "next/headers";

import type { Me } from "@/lib/api";

// Внутри Docker-сети — по service-имени; снаружи браузер ходит через /api (rewrite).
const INTERNAL = process.env.API_INTERNAL_URL ?? "http://api:8000";
const SESSION_COOKIE = "hs_session";

export type ReadyResponse = {
  ready: boolean;
  checks: Record<string, string>;
};

export type HealthResponse = {
  status: string;
  service: string;
  version: string;
  environment: string;
  uptime_seconds: number;
};

async function get<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${INTERNAL}${path}`, { cache: "no-store" });
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export const getHealth = () => get<HealthResponse>("/api/v1/healthz");
export const getReady = () => get<ReadyResponse>("/api/v1/readyz");

export type MeResult = { status: "ok"; me: Me } | { status: "unauthenticated" };

/** Профиль текущего сотрудника или unauthenticated (нет cookie / 401 от API). */
export async function getMe(): Promise<MeResult> {
  const session = (await cookies()).get(SESSION_COOKIE);
  if (!session) return { status: "unauthenticated" };

  const res = await fetch(`${INTERNAL}/api/v1/auth/me`, {
    headers: { cookie: `${SESSION_COOKIE}=${session.value}` },
    cache: "no-store",
  });
  if (res.status === 401) return { status: "unauthenticated" };
  if (!res.ok) throw new Error(`GET /auth/me failed: ${res.status}`);
  return { status: "ok", me: (await res.json()) as Me };
}
