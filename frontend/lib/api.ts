// Клиентская обёртка над API (браузер). Серверная — lib/api-server.ts.
//
// - запросы идут на тот же origin (/api/* проксируется на API, см. next.config.mjs);
// - credentials: "include" — браузер шлёт HttpOnly-cookie сессии;
// - на небезопасных методах добавляется X-CSRF-Token из cookie csrf_token;
// - ошибки API ({"error": {code, message, details}}) превращаются в ApiError.

export type StaffRole = "hotel_admin" | "reception";

export type Me = {
  staff: {
    id: string;
    email: string;
    full_name: string;
    role: StaffRole;
    locale: string;
    last_login_at: string | null;
  };
  hotel: { id: string; slug: string; name: string; timezone: string; default_locale: string };
  session: { created_at: string; absolute_expires_at: string };
};

export type ApiErrorBody = {
  error: { code: string; message: string; details: Record<string, unknown> };
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
export const CSRF_COOKIE = "csrf_token";
export const CSRF_HEADER = "X-CSRF-Token";

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split("; ")) {
    if (part.startsWith(prefix)) return decodeURIComponent(part.slice(prefix.length));
  }
  return null;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (UNSAFE_METHODS.has(method)) {
    const token = readCookie(CSRF_COOKIE);
    if (token) headers.set(CSRF_HEADER, token);
  }

  const response = await fetch(path, { ...init, method, headers, credentials: "include" });
  if (response.status === 204) return undefined as T;

  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = (body as ApiErrorBody | null)?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "http_error",
      error?.message ?? response.statusText,
      error?.details ?? {},
    );
  }
  return body as T;
}

export const authApi = {
  login: (hotelSlug: string, email: string, password: string) =>
    apiFetch<{ staff_user_id: string; hotel_id: string; role: StaffRole }>(
      "/api/v1/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ hotel_slug: hotelSlug, email, password }),
      },
    ),
  logout: () => apiFetch<void>("/api/v1/auth/logout", { method: "POST" }),
  me: () => apiFetch<Me>("/api/v1/auth/me"),
};
