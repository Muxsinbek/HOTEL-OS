// Ручки дашборда ресепшена. Клиентская часть: cookie сессии и X-CSRF-Token
// добавляет apiFetch (lib/api.ts).
import { apiFetch } from "@/lib/api";
import type { I18nText } from "@/lib/locale";

export type RequestStatus = "new" | "accepted" | "in_progress" | "done" | "cancelled";

export type StaffRequest = {
  id: string;
  number: number;
  room_number: string;
  room_id: string;
  service_code: string;
  service_title: I18nText;
  status: RequestStatus;
  payload: Record<string, unknown>;
  translation: { to: string; from: string; fields: Record<string, string> } | null;
  locale: string;
  assigned_staff_id: string | null;
  assigned_staff_name: string | null;
  feedback: "up" | "down" | null;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
};

export type StaffService = {
  code: string;
  title: I18nText;
  description: I18nText;
  icon: string | null;
  form_schema: Record<string, unknown>;
};

export type HistoryPage = { items: StaffRequest[]; next_cursor: string | null };

export type TelegramState = {
  chats: {
    id: string;
    chat_id: number;
    title: string | null;
    is_active: boolean;
    locale: string;
    created_at: string;
  }[];
  me_linked: boolean;
};

export type LinkCode = { code: string; expires_at: string; command: string };

const query = (params: Record<string, string | number | undefined>) => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
};

export const requestsApi = {
  list: (params: { scope?: string; room?: string; service_code?: string; limit?: number } = {}) =>
    apiFetch<StaffRequest[]>(`/api/v1/staff/requests${query(params)}`),
  one: (id: string) => apiFetch<StaffRequest>(`/api/v1/staff/requests/${id}`),
  history: (params: { cursor?: string; room?: string; service_code?: string; limit?: number }) =>
    apiFetch<HistoryPage>(`/api/v1/staff/requests/history${query(params)}`),
  services: () => apiFetch<StaffService[]>("/api/v1/staff/services"),
  transition: (id: string, to_status: RequestStatus, comment?: string) =>
    apiFetch<StaffRequest>(`/api/v1/staff/requests/${id}/transitions`, {
      method: "POST",
      body: JSON.stringify(comment ? { to_status, comment } : { to_status }),
    }),
};

export const telegramApi = {
  state: () => apiFetch<TelegramState>("/api/v1/staff/telegram"),
  meCode: () => apiFetch<LinkCode>("/api/v1/staff/telegram/me-code", { method: "POST" }),
  linkCode: () => apiFetch<LinkCode>("/api/v1/admin/telegram/link-code", { method: "POST" }),
  unlink: (id: string) =>
    apiFetch<TelegramState>(`/api/v1/admin/telegram/chats/${id}`, { method: "DELETE" }),
};
