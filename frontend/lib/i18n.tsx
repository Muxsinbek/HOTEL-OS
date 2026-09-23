"use client";

// Свой крошечный i18n вместо next-intl: гостю нужен один словарь на язык сессии и
// подстановка {placeholders}. Библиотека с роутингом по локали добавила бы килобайты
// к первому экрану — язык приходит из гостевой сессии, а не из URL.
//
// Чистые функции и типы живут в lib/locale.ts: их зовёт и серверный рендер, а из
// модуля с "use client" сервер функции вызывать не может.
import { createContext, useContext, type ReactNode } from "react";

import { format, pickText, type I18nText, type Locale, type Messages } from "@/lib/locale";

export { LOCALES, format, isLocale, pickText } from "@/lib/locale";
export type { I18nText, Locale, Messages } from "@/lib/locale";

type Ctx = { locale: Locale; messages: Messages; fallback: Messages };

const I18nContext = createContext<Ctx | null>(null);

export function I18nProvider({
  locale,
  messages,
  fallback,
  children,
}: {
  locale: Locale;
  messages: Messages;
  fallback: Messages;
  children: ReactNode;
}) {
  return (
    <I18nContext.Provider value={{ locale, messages, fallback }}>{children}</I18nContext.Provider>
  );
}

export function useI18n() {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n вне I18nProvider");
  const { locale, messages, fallback } = ctx;
  return {
    locale,
    /** Строка интерфейса. Нет в словаре языка — берём английскую, а не пустоту. */
    t: (key: string, vars?: Record<string, string | number>): string =>
      format(messages[key] ?? fallback[key] ?? key, vars),
    /** Строка из каталога услуг ({en, ru, uz}). */
    text: (value: I18nText | undefined): string => pickText(value, locale),
  };
}
