// Серверная часть гостевых страниц: ходит в API по внутренней сети и пробрасывает
// cookie гостевой сессии. Первый экран рисуется на сервере — гостю на 3G нечего ждать
// загрузки JS, чтобы увидеть меню.
import { cookies, headers } from "next/headers";
import { cache } from "react";

import en from "@/messages/en.json";
import ru from "@/messages/ru.json";
import uz from "@/messages/uz.json";
import type { GuestContext, GuestRequest, GuestRequestDetail, GuestService } from "@/lib/guest-api";
import { isLocale, type Locale, type Messages } from "@/lib/locale";

const INTERNAL = process.env.API_INTERNAL_URL ?? "http://api:8000";
const SESSION_COOKIE = "hg_session";

const DICTIONARIES: Record<Locale, Messages> = {
  en: en as Messages,
  ru: ru as Messages,
  uz: uz as Messages,
};

/** Словарь без служебных ключей (__review в uz — пометка для вычитки, не строка UI). */
function dictionary(locale: Locale): Messages {
  return Object.fromEntries(
    Object.entries(DICTIONARIES[locale]).filter(([key]) => !key.startsWith("__")),
  );
}

export function messagesFor(locale: Locale): { messages: Messages; fallback: Messages } {
  return { messages: dictionary(locale), fallback: dictionary("en") };
}

export type GuestResult<T> = { status: "ok"; data: T } | { status: "no-session" };

async function guestGet<T>(path: string): Promise<GuestResult<T>> {
  const session = (await cookies()).get(SESSION_COOKIE);
  if (!session) return { status: "no-session" };
  const response = await fetch(`${INTERNAL}${path}`, {
    headers: { cookie: `${SESSION_COOKIE}=${session.value}` },
    cache: "no-store",
  });
  if (response.status === 401) return { status: "no-session" };
  if (!response.ok) throw new Error(`GET ${path} → ${response.status}`);
  return { status: "ok", data: (await response.json()) as T };
}

/** Контекст сессии; cache — один запрос на рендер (layout + страница). */
export const guestContext = cache(() => guestGet<GuestContext>("/api/v1/guest/me"));

export const guestServices = cache(() => guestGet<GuestService[]>("/api/v1/guest/services"));

export const guestRequests = () => guestGet<GuestRequest[]>("/api/v1/guest/requests");

export const guestRequest = (id: string) =>
  guestGet<GuestRequestDetail>(`/api/v1/guest/requests/${encodeURIComponent(id)}`);

export function localeOf(context: GuestContext): Locale {
  return isLocale(context.session.locale) ? context.session.locale : "en";
}

/**
 * Язык до появления сессии (страница обмена QR-токена): по Accept-Language браузера.
 * Дальше язык живёт в сессии на сервере, а не в localStorage.
 */
export async function browserLocale(): Promise<Locale> {
  const header = (await headers()).get("accept-language") ?? "";
  for (const part of header.split(",")) {
    const tag = part.split(";")[0]?.trim().slice(0, 2).toLowerCase();
    if (isLocale(tag)) return tag;
  }
  return "en";
}
