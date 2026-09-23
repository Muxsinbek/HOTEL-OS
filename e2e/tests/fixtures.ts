import { expect, request, type APIRequestContext } from "@playwright/test";

import { API_URL } from "../playwright.config";

const ADMIN = process.env.SEED_ADMIN_EMAIL ?? "admin@demo.hotelos.uz";
const RECEPTION = process.env.SEED_RECEPTION_EMAIL ?? "reception@demo.hotelos.uz";
const PASSWORD = process.env.SEED_STAFF_PASSWORD ?? "demo-password-2026";
const SLUG = process.env.SEED_HOTEL_SLUG ?? "demo";

/** Сотрудник демо-отеля с живой сессией и CSRF-заголовком на небезопасных методах. */
export class Staff {
  private constructor(
    readonly api: APIRequestContext,
    private readonly csrf: string,
  ) {}

  static async login(email: string): Promise<Staff> {
    const api = await request.newContext({ baseURL: API_URL });
    const response = await api.post("/api/v1/auth/login", {
      data: { hotel_slug: SLUG, email, password: PASSWORD },
    });
    expect(response.ok(), `вход ${email}: ${response.status()} ${await response.text()}`).toBe(
      true,
    );
    const cookies = await api.storageState();
    const csrf = cookies.cookies.find((cookie) => cookie.name === "csrf_token")?.value ?? "";
    expect(csrf, "csrf_token не выдан").not.toBe("");
    return new Staff(api, csrf);
  }

  static admin = () => Staff.login(ADMIN);
  static reception = () => Staff.login(RECEPTION);

  post(path: string, data?: unknown) {
    return this.api.post(path, { headers: { "X-CSRF-Token": this.csrf }, data });
  }

  delete(path: string) {
    return this.api.delete(path, { headers: { "X-CSRF-Token": this.csrf } });
  }

  get(path: string) {
    return this.api.get(path);
  }

  dispose() {
    return this.api.dispose();
  }
}

export type Room = { id: string; number: string };

/** Номер демо-отеля по порядку с конца: 105 живёт дальше от демо-заявок на 101. */
export async function lastRoom(staff: Staff): Promise<Room> {
  const response = await staff.get("/api/v1/admin/rooms");
  expect(response.ok()).toBe(true);
  const rooms = (await response.json()) as Room[];
  expect(rooms.length).toBeGreaterThan(0);
  return rooms[rooms.length - 1];
}

/**
 * Свежий QR номера. Ротация заодно гасит гостевые сессии прошлого прогона —
 * каждый тест начинается с чистого номера.
 */
export async function freshToken(staff: Staff, room: Room): Promise<string> {
  const response = await staff.post(`/api/v1/admin/rooms/${room.id}/token`);
  expect(response.ok(), `выпуск QR: ${response.status()}`).toBe(true);
  return (await response.json()).token as string;
}

export async function revokeToken(staff: Staff, room: Room): Promise<void> {
  const response = await staff.delete(`/api/v1/admin/rooms/${room.id}/token`);
  expect(response.status()).toBe(204);
}

export async function setStatus(
  reception: Staff,
  requestId: string,
  status: "accepted" | "in_progress" | "done" | "cancelled",
): Promise<void> {
  const response = await reception.post(`/api/v1/staff/requests/${requestId}/transitions`, {
    to_status: status,
  });
  expect(response.ok(), `смена статуса: ${response.status()} ${await response.text()}`).toBe(true);
}
