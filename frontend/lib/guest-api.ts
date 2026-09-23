// Клиент гостевого API (браузер). Cookies hg_session/hg_csrf — first-party,
// запросы идут на тот же origin (/api/* → API, см. next.config.mjs).
import { ApiError, readCookie, type ApiErrorBody } from "@/lib/api";
import type { I18nText, Locale } from "@/lib/locale";

export { ApiError };

export const GUEST_CSRF_COOKIE = "hg_csrf";
const CSRF_HEADER = "X-CSRF-Token";
const UNSAFE = new Set(["POST", "PATCH", "DELETE"]);

export type GuestContext = {
  hotel: { name: string; default_locale: string };
  room: { number: string };
  session: { expires_at: string; locale: string };
};

export type GuestService = {
  code: string;
  title: I18nText;
  description: I18nText;
  icon: string | null;
  form_schema: Record<string, unknown>;
};

export type RequestStatus = "new" | "accepted" | "in_progress" | "done" | "cancelled";

export type GuestRequest = {
  id: string;
  number: number;
  service_code: string;
  status: RequestStatus;
  payload: Record<string, unknown>;
  locale: string;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
};

export type GuestRequestDetail = GuestRequest & {
  history: { status: RequestStatus; at: string }[];
  feedback: "up" | "down" | null;
};

async function toApiError(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null);
  const error = (body as ApiErrorBody | null)?.error;
  return new ApiError(
    response.status,
    error?.code ?? "http_error",
    error?.message ?? response.statusText,
    error?.details ?? {},
  );
}

async function guestFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (UNSAFE.has(method)) {
    const token = readCookie(GUEST_CSRF_COOKIE);
    if (token) headers.set(CSRF_HEADER, token);
  }
  const response = await fetch(path, { ...init, method, headers, credentials: "include" });
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

export const guestApi = {
  /** Обмен QR-токена на сессию. Единственная ручка без cookie. */
  startSession: (token: string, locale?: Locale) =>
    guestFetch<GuestContext>("/api/v1/guest/sessions", {
      method: "POST",
      referrerPolicy: "no-referrer", // токен не должен уехать в Referer даже на свой origin
      ...json(locale ? { token, locale } : { token }),
    }),
  me: () => guestFetch<GuestContext>("/api/v1/guest/me"),
  setLocale: (locale: Locale) =>
    guestFetch<GuestContext>("/api/v1/guest/me", { method: "PATCH", ...json({ locale }) }),
  services: () => guestFetch<GuestService[]>("/api/v1/guest/services"),
  requests: () => guestFetch<GuestRequest[]>("/api/v1/guest/requests"),
  request: (id: string) => guestFetch<GuestRequestDetail>(`/api/v1/guest/requests/${id}`),
  create: (serviceCode: string, payload: Record<string, unknown>, idempotencyKey: string) =>
    guestFetch<GuestRequest>("/api/v1/guest/requests", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      ...json({ service_code: serviceCode, payload }),
    }),
  cancel: (id: string) =>
    guestFetch<GuestRequest>(`/api/v1/guest/requests/${id}/cancel`, { method: "POST" }),
  rate: (id: string, rating: "up" | "down") =>
    guestFetch<GuestRequestDetail>(`/api/v1/guest/requests/${id}/feedback`, {
      method: "POST",
      ...json({ rating }),
    }),
};

/**
 * Ключ идемпотентности: один на попытку отправки, переиспользуется при ретраях —
 * иначе «сеть моргнула, нажал ещё раз» приедет вторым такси.
 * Формат бэкенда: 8–64 символа из [A-Za-z0-9_.:-].
 */
export function newIdempotencyKey(): string {
  const uuid =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  return uuid.replace(/[^A-Za-z0-9_.:-]/g, "-");
}
