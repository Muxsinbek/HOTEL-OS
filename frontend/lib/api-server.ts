// Серверная обёртка (Server Components): ходит в API напрямую по сети Docker
// и пробрасывает cookie сессии из входящего запроса браузера.
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { cache } from "react";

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

export type ServerResult<T> =
  | { status: "ok"; data: T }
  | { status: "unauthenticated" }
  | { status: "forbidden" };

/** GET к API от имени текущего сотрудника (cookie сессии пробрасывается). */
export async function serverGet<T>(path: string): Promise<ServerResult<T>> {
  const session = (await cookies()).get(SESSION_COOKIE);
  if (!session) return { status: "unauthenticated" };

  const res = await fetch(`${INTERNAL}${path}`, {
    headers: { cookie: `${SESSION_COOKIE}=${session.value}` },
    cache: "no-store",
  });
  if (res.status === 401) return { status: "unauthenticated" };
  if (res.status === 403) return { status: "forbidden" };
  if (!res.ok) throw new Error(`GET ${path} failed: ${res.status}`);
  return { status: "ok", data: (await res.json()) as T };
}

export type MeResult = { status: "ok"; me: Me } | { status: "unauthenticated" };

/** Профиль текущего сотрудника; cache — один запрос на рендер (layout + страница). */
export const getMe = cache(async (): Promise<MeResult> => {
  const result = await serverGet<Me>("/api/v1/auth/me");
  return result.status === "ok" ? { status: "ok", me: result.data } : { status: "unauthenticated" };
});

/**
 * Сотрудник этого отеля или редирект: нет сессии → вход; чужой slug → свой отель;
 * временный пароль не сменён → страница смены пароля (API до смены пускает только в
 * /auth/*); admin: true и роль не hotel_admin → главная (API всё равно ответит 403).
 */
export async function requireStaff(
  slug: string,
  opts: { admin?: boolean; allowPendingPassword?: boolean } = {},
): Promise<Me> {
  const result = await getMe();
  if (result.status === "unauthenticated") redirect(`/${slug}/login`);
  const { me } = result;
  if (me.hotel.slug !== slug) redirect(`/${me.hotel.slug}/app`);
  if (me.staff.must_change_password && !opts.allowPendingPassword) redirect(`/${slug}/password`);
  if (opts.admin && me.staff.role !== "hotel_admin") redirect(`/${slug}/app`);
  return me;
}
