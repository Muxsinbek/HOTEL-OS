// payload заявки → человеческий текст по form_schema услуги.
// Те же правила, что у бота (backend/app/modules/telegram/messages.py): подписи из
// x-label, варианты из x-enum-labels. Ресепшен не должен читать JSON.
import { pickText, type I18nText, type Locale } from "@/lib/locale";

export type PayloadRow = { name: string; label: string; value: string };

type Schema = Record<string, unknown>;

const isObject = (value: unknown): value is Schema =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const YES: Record<string, string> = { ru: "Да", en: "Yes", uz: "Ha" };
const NO: Record<string, string> = { ru: "Нет", en: "No", uz: "Yo'q" };

function labelOf(field: Schema, name: string, locale: Locale): string {
  const label = field["x-label"];
  return isObject(label) ? pickText(label as I18nText, locale) || name : name;
}

function optionLabel(field: Schema, value: string, locale: Locale): string {
  const labels = field["x-enum-labels"];
  const option = isObject(labels) ? labels[value] : undefined;
  return isObject(option) ? pickText(option as I18nText, locale) || value : value;
}

function formatValue(field: Schema, value: unknown, locale: Locale): string {
  if (typeof value === "boolean") return value ? YES[locale] : NO[locale];
  if (Array.isArray(value)) {
    return value.map((item) => optionLabel(field, String(item), locale)).join(", ");
  }
  if (Array.isArray(field.enum) && typeof value === "string") {
    return optionLabel(field, value, locale);
  }
  if (field.format === "date-time" && typeof value === "string") {
    const date = new Date(value);
    return Number.isNaN(date.getTime())
      ? value
      : date.toLocaleString(locale, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  return String(value ?? "");
}

export function renderPayload(
  formSchema: Schema | undefined,
  payload: Record<string, unknown>,
  locale: Locale,
): PayloadRow[] {
  const properties = isObject(formSchema?.properties) ? (formSchema!.properties as Schema) : {};
  const declared = Array.isArray(formSchema?.["x-order"])
    ? (formSchema!["x-order"] as string[])
    : Object.keys(properties);
  const names = [...declared, ...Object.keys(properties).filter((key) => !declared.includes(key))];
  // Поля, которых нет в схеме (услугу поменяли после создания заявки), всё равно
  // показываем: заявка уже принята и её содержимое важнее аккуратности схемы.
  const extra = Object.keys(payload).filter((key) => !names.includes(key));

  const rows: PayloadRow[] = [];
  for (const name of [...names, ...extra]) {
    if (!(name in payload)) continue;
    const field = isObject(properties[name]) ? (properties[name] as Schema) : {};
    const value = formatValue(field, payload[name], locale);
    if (!value) continue;
    rows.push({ name, label: labelOf(field, name, locale), value });
  }
  return rows;
}

/** Сколько минут заявка ждёт ответа. */
export function waitingMinutes(createdAt: string, now: number): number {
  return Math.max(0, Math.floor((now - new Date(createdAt).getTime()) / 60000));
}

export function formatWaiting(minutes: number): string {
  if (minutes < 60) return `${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  return `${hours} ч ${minutes % 60} мин`;
}
