// Языки и работа со строками — без React и без "use client": этим пользуется и
// серверный рендер (layout, меню), и клиентские компоненты.
export const LOCALES = ["en", "ru", "uz"] as const;
export type Locale = (typeof LOCALES)[number];
export type Messages = Record<string, string>;
/** Строка каталога услуг: {en, ru, uz} прямо из БД. */
export type I18nText = Partial<Record<Locale, string>> & Record<string, string | undefined>;

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}

export function format(template: string, vars?: Record<string, string | number>): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) =>
    name in vars ? String(vars[name]) : match,
  );
}

/** Выбор языка для строки каталога: свой → английский → русский. */
export function pickText(value: I18nText | undefined, locale: Locale): string {
  return value?.[locale] ?? value?.en ?? value?.ru ?? "";
}
