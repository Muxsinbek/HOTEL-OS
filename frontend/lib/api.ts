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

<<<<<<< HEAD
function request(path: string, init: RequestInit): Promise<Response> {
=======
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (UNSAFE_METHODS.has(method)) {
    const token = readCookie(CSRF_COOKIE);
    if (token) headers.set(CSRF_HEADER, token);
  }
<<<<<<< HEAD
  return fetch(path, { ...init, method, headers, credentials: "include" });
}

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

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await request(path, init);
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Запрос, отвечающий файлом (PDF): Blob + имя из Content-Disposition. */
export async function apiDownload(
  path: string,
  init: RequestInit = {},
): Promise<{ blob: Blob; filename: string; headers: Headers }> {
  const response = await request(path, init);
  if (!response.ok) throw await toApiError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "download";
  return { blob: await response.blob(), filename, headers: response.headers };
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

const json = (body: unknown): RequestInit => ({ body: JSON.stringify(body) });

=======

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

>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
export const authApi = {
  login: (hotelSlug: string, email: string, password: string) =>
    apiFetch<{ staff_user_id: string; hotel_id: string; role: StaffRole }>(
      "/api/v1/auth/login",
<<<<<<< HEAD
      { method: "POST", ...json({ hotel_slug: hotelSlug, email, password }) },
=======
      {
        method: "POST",
        body: JSON.stringify({ hotel_slug: hotelSlug, email, password }),
      },
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    ),
  logout: () => apiFetch<void>("/api/v1/auth/logout", { method: "POST" }),
  me: () => apiFetch<Me>("/api/v1/auth/me"),
};
<<<<<<< HEAD

// ── Админка отеля (hotel_admin) ─────────────────────────────────

export type AdminRoom = {
  id: string;
  number: string;
  floor: number | null;
  is_active: boolean;
  qr_issued_at: string | null;
};

export type StaffMember = {
  id: string;
  email: string;
  full_name: string;
  role: StaffRole;
  is_active: boolean;
  locale: string;
  last_login_at: string | null;
  failed_attempts: number;
  locked_until: string | null;
};

export type HotelServiceItem = {
  code: string;
  title: Record<string, string>;
  icon: string | null;
  is_enabled: boolean;
  sort_order: number;
};

const ADMIN = "/api/v1/admin";

export const roomsApi = {
  list: () => apiFetch<AdminRoom[]>(`${ADMIN}/rooms`),
  bulkCreate: (numbers: string, floor: number | null) =>
    apiFetch<{ created: AdminRoom[]; skipped: string[] }>(`${ADMIN}/rooms/bulk`, {
      method: "POST",
      ...json({ numbers, floor }),
    }),
  update: (id: string, changes: Partial<Pick<AdminRoom, "number" | "floor" | "is_active">>) =>
    apiFetch<AdminRoom>(`${ADMIN}/rooms/${id}`, { method: "PATCH", ...json(changes) }),
  remove: (id: string) => apiFetch<void>(`${ADMIN}/rooms/${id}`, { method: "DELETE" }),
  revokeQr: (id: string) => apiFetch<void>(`${ADMIN}/rooms/${id}/token`, { method: "DELETE" }),
  /** Выпуск QR + PDF. rotate=false — только номера без QR. */
  printPlates: (roomIds: string[] | null, rotate: boolean) =>
    apiDownload(`${ADMIN}/rooms/qr-plates`, {
      method: "POST",
      ...json({ room_ids: roomIds, rotate }),
    }),
};

export const staffApi = {
  list: () => apiFetch<StaffMember[]>(`${ADMIN}/staff`),
  create: (body: { email: string; full_name: string; role: StaffRole; password?: string }) =>
    apiFetch<{ staff: StaffMember; temporary_password: string | null }>(`${ADMIN}/staff`, {
      method: "POST",
      ...json(body),
    }),
  update: (id: string, changes: Partial<Pick<StaffMember, "full_name" | "role" | "locale">>) =>
    apiFetch<StaffMember>(`${ADMIN}/staff/${id}`, { method: "PATCH", ...json(changes) }),
  action: (id: string, action: "deactivate" | "activate" | "unlock") =>
    apiFetch<StaffMember>(`${ADMIN}/staff/${id}/${action}`, { method: "POST" }),
  resetPassword: (id: string) =>
    apiFetch<{ temporary_password: string | null; revoked_sessions: number }>(
      `${ADMIN}/staff/${id}/reset-password`,
      { method: "POST", ...json({}) },
    ),
};

export const servicesApi = {
  list: () => apiFetch<HotelServiceItem[]>(`${ADMIN}/services`),
  update: (code: string, body: { is_enabled: boolean; sort_order?: number }) =>
    apiFetch<HotelServiceItem>(`${ADMIN}/services/${code}`, { method: "PUT", ...json(body) }),
};
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
