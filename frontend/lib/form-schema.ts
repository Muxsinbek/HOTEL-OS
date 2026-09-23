// Форма услуги рисуется по её form_schema (JSON Schema 2020-12) — той же, по которой
// бэкенд валидирует payload. Рендерер намеренно ограничен: пять виджетов под палец плюс
// два, без которых не живёт текущий каталог (мультивыбор и переключатель).
//
// Всё, что схема просит сверх набора, — ошибка разработки, а не повод нарисовать
// «input type=text» и надеяться: в dev planForm бросает исключение, в prod пишет в консоль
// и помечает форму непригодной, если без поля заявку не отправить.
import type { I18nText } from "@/lib/locale";

export type WidgetKind = "text" | "comment" | "number" | "time" | "choice" | "toggle";

type Base = { name: string; label: I18nText; required: boolean };

export type Widget =
  | (Base & { kind: "text"; multiline: boolean; minLength: number; maxLength: number })
  | (Base & { kind: "comment"; maxLength: number })
  | (Base & { kind: "number"; min: number; max: number; fallback: number })
  | (Base & { kind: "time" })
  | (Base & {
      kind: "choice";
      multiple: boolean;
      minItems: number;
      options: { value: string; label: I18nText }[];
      fallback: string | null;
    })
  | (Base & { kind: "toggle"; fallback: boolean });

export type DroppedField = { name: string; reason: string };

export type FormPlan = {
  fields: Widget[];
  dropped: DroppedField[];
  /** Без одного из отброшенных полей заявку не принять — форму показывать нельзя. */
  unusable: boolean;
};

export class UnsupportedFieldError extends Error {
  constructor(
    readonly field: string,
    readonly reason: string,
  ) {
    super(`form_schema: поле «${field}» не поддерживается рендерером (${reason})`);
    this.name = "UnsupportedFieldError";
  }
}

export type FormValue = string | number | boolean | string[] | null;
export type FormValues = Record<string, FormValue>;

type JsonObject = Record<string, unknown>;

const isObject = (value: unknown): value is JsonObject =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const asStrings = (value: unknown): string[] | null =>
  Array.isArray(value) && value.every((item) => typeof item === "string")
    ? (value as string[])
    : null;

/** x-label/x-enum-labels — {en, ru, uz}; всё, что не строка, отбрасываем молча. */
function i18nText(value: unknown): I18nText {
  if (!isObject(value)) return {};
  return Object.fromEntries(
    Object.entries(value).filter(([, text]) => typeof text === "string"),
  ) as I18nText;
}

const label = (field: JsonObject): I18nText => i18nText(field["x-label"]);

// Число рисуется чипсами, поэтому вариантов должно быть обозримо мало.
const MAX_NUMBER_CHOICES = 12;
// Строка длиннее — это уже не «куда поедете», а рассказ: textarea.
const MULTILINE_FROM = 200;

function options(field: JsonObject, values: string[]): { value: string; label: I18nText }[] {
  const labels = isObject(field["x-enum-labels"]) ? field["x-enum-labels"] : {};
  return values.map((value) => {
    const text = i18nText(labels[value]);
    return { value, label: Object.keys(text).length > 0 ? text : { en: value } };
  });
}

function widgetFor(name: string, field: JsonObject, required: boolean): Widget {
  const base = { name, label: label(field), required };
  const type = field.type;

  if (type === "boolean") {
    return { ...base, kind: "toggle", fallback: field.default === true };
  }

  if (type === "string") {
    const values = asStrings(field.enum);
    if (values) {
      return {
        ...base,
        kind: "choice",
        multiple: false,
        minItems: required ? 1 : 0,
        options: options(field, values),
        fallback: typeof field.default === "string" ? field.default : null,
      };
    }
    if (field.format === "date-time") return { ...base, kind: "time" };
    if (field.format !== undefined) {
      throw new UnsupportedFieldError(name, `format: ${String(field.format)}`);
    }
    const maxLength = typeof field.maxLength === "number" ? field.maxLength : 500;
    const minLength = typeof field.minLength === "number" ? field.minLength : 0;
    // «comment» — единственное поле, которое каталог трактует как свободную приписку.
    if (name === "comment" && !required) return { ...base, kind: "comment", maxLength };
    return { ...base, kind: "text", multiline: maxLength > MULTILINE_FROM, minLength, maxLength };
  }

  if (type === "integer") {
    const { minimum, maximum } = field;
    if (typeof minimum !== "number" || typeof maximum !== "number") {
      throw new UnsupportedFieldError(name, "integer без minimum/maximum");
    }
    if (maximum - minimum + 1 > MAX_NUMBER_CHOICES) {
      throw new UnsupportedFieldError(name, `слишком широкий диапазон ${minimum}–${maximum}`);
    }
    return {
      ...base,
      kind: "number",
      min: minimum,
      max: maximum,
      fallback: typeof field.default === "number" ? field.default : minimum,
    };
  }

  if (type === "array") {
    const items = isObject(field.items) ? field.items : null;
    const values = items && items.type === "string" ? asStrings(items.enum) : null;
    if (!values) throw new UnsupportedFieldError(name, "array без items.enum строк");
    return {
      ...base,
      kind: "choice",
      multiple: true,
      minItems: typeof field.minItems === "number" ? field.minItems : required ? 1 : 0,
      options: options(field, values),
      fallback: null,
    };
  }

  throw new UnsupportedFieldError(name, `type: ${JSON.stringify(type)}`);
}

/**
 * Схема услуги → список виджетов в порядке x-order.
 * dev (по умолчанию вне production): первое же неподдерживаемое поле роняет рендер.
 */
export function planForm(schema: unknown, opts: { dev?: boolean } = {}): FormPlan {
  const dev = opts.dev ?? process.env.NODE_ENV !== "production";
  if (!isObject(schema) || !isObject(schema.properties)) {
    throw new UnsupportedFieldError("", "form_schema без properties");
  }
  const properties = schema.properties;
  const required = new Set(asStrings(schema.required) ?? []);
  const order = asStrings(schema["x-order"]) ?? Object.keys(properties);
  const names = [...order.filter((n) => n in properties), ...Object.keys(properties).filter((n) => !order.includes(n))];

  const fields: Widget[] = [];
  const dropped: DroppedField[] = [];
  let unusable = false;

  for (const name of names) {
    const field = properties[name];
    if (!isObject(field)) {
      if (dev) throw new UnsupportedFieldError(name, "описание поля не объект");
      dropped.push({ name, reason: "описание поля не объект" });
      unusable ||= required.has(name);
      continue;
    }
    try {
      fields.push(widgetFor(name, field, required.has(name)));
    } catch (error) {
      if (dev || !(error instanceof UnsupportedFieldError)) throw error;
      // prod: кривой дефолт не рисуем. Поле обязательное — форма бесполезна целиком.
      console.error("form_schema: поле пропущено", { field: name, reason: error.reason });
      dropped.push({ name, reason: error.reason });
      unusable ||= required.has(name);
    }
  }
  return { fields, dropped, unusable };
}

export function initialValues(fields: Widget[]): FormValues {
  const values: FormValues = {};
  for (const field of fields) {
    if (field.kind === "number") values[field.name] = field.fallback;
    else if (field.kind === "toggle") values[field.name] = field.fallback;
    else if (field.kind === "choice") {
      values[field.name] = field.multiple ? [] : field.fallback;
    } else if (field.kind === "time") values[field.name] = null; // null — «сейчас»
    else values[field.name] = "";
  }
  return values;
}

/** Ключи ошибок (form.error.*) по полям; пусто — можно отправлять. */
export function validate(fields: Widget[], values: FormValues): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const value = values[field.name];
    if (field.kind === "text") {
      const text = typeof value === "string" ? value.trim() : "";
      if (field.required && !text) errors[field.name] = "form.error.required";
      else if (text && text.length < field.minLength) errors[field.name] = "form.error.tooShort";
    } else if (field.kind === "choice") {
      const chosen = Array.isArray(value) ? value.length : value ? 1 : 0;
      if (chosen < field.minItems) {
        errors[field.name] = field.multiple ? "form.error.chooseOne" : "form.error.required";
      }
    } else if (field.kind === "number" && field.required && typeof value !== "number") {
      errors[field.name] = "form.error.required";
    }
  }
  return errors;
}

/**
 * Значения формы → payload заявки.
 * Пустые необязательные поля не отправляются вовсе: схема запрещает лишние ключи,
 * а «пустая строка» и «не указано» — разные вещи.
 * Время: null у обязательного поля означает «сейчас», у необязательного — «как можно скорее»,
 * то есть ключ опускается. Смещение зоны обязательно — его даёт toISOString (UTC).
 */
export function toPayload(fields: Widget[], values: FormValues, now: Date = new Date()) {
  const payload: Record<string, unknown> = {};
  for (const field of fields) {
    const value = values[field.name];
    switch (field.kind) {
      case "text":
      case "comment": {
        const text = typeof value === "string" ? value.trim() : "";
        if (text) payload[field.name] = text;
        break;
      }
      case "number":
        if (typeof value === "number") payload[field.name] = value;
        break;
      case "toggle":
        payload[field.name] = value === true;
        break;
      case "time":
        if (typeof value === "string") payload[field.name] = new Date(value).toISOString();
        else if (field.required) payload[field.name] = now.toISOString();
        break;
      case "choice":
        if (field.multiple) {
          const chosen = Array.isArray(value) ? value : [];
          if (chosen.length) payload[field.name] = chosen;
        } else if (typeof value === "string" && value) payload[field.name] = value;
        break;
    }
  }
  return payload;
}
