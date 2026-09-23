import { describe, expect, it } from "vitest";

import {
  initialValues,
  planForm,
  toPayload,
  UnsupportedFieldError,
  validate,
  type Widget,
} from "@/lib/form-schema";

const DEV = { dev: true };
const PROD = { dev: false };

/** Схема услуги в том же виде, в каком её отдаёт /guest/services. */
function schema(properties: Record<string, unknown>, required: string[] = []) {
  return {
    $schema: "https://json-schema.org/draft/2020-12/schema",
    type: "object",
    additionalProperties: false,
    required,
    properties,
    "x-order": Object.keys(properties),
  };
}

const label = { en: "Where to?", ru: "Куда поедете?", uz: "Qayerga borasiz?" };

const only = (plan: { fields: Widget[] }) => {
  expect(plan.fields).toHaveLength(1);
  return plan.fields[0];
};

describe("виджет по типу поля", () => {
  it("строка → текст, длинная строка → многострочный", () => {
    const short = only(
      planForm(schema({ destination: { type: "string", minLength: 2, maxLength: 200, "x-label": label } }, ["destination"]), DEV),
    );
    expect(short).toMatchObject({
      kind: "text",
      name: "destination",
      required: true,
      multiline: false,
      minLength: 2,
      maxLength: 200,
      label,
    });

    const long = only(planForm(schema({ message: { type: "string", maxLength: 1000 } }), DEV));
    expect(long).toMatchObject({ kind: "text", multiline: true });
  });

  it("целое с границами → чипсы-числа", () => {
    const field = only(
      planForm(schema({ passengers: { type: "integer", minimum: 1, maximum: 8, default: 2 } }), DEV),
    );
    expect(field).toMatchObject({ kind: "number", min: 1, max: 8, fallback: 2 });
  });

  it("date-time → чипсы времени", () => {
    const field = only(
      planForm(schema({ pickup_time: { type: "string", format: "date-time" } }), DEV),
    );
    expect(field).toMatchObject({ kind: "time", required: false });
  });

  it("enum строк → выбор одного, с подписями вариантов", () => {
    const field = only(
      planForm(
        schema(
          {
            direction: {
              type: "string",
              enum: ["to_airport", "from_airport"],
              "x-enum-labels": { to_airport: { en: "To the airport", ru: "В аэропорт" } },
            },
          },
          ["direction"],
        ),
        DEV,
      ),
    );
    expect(field).toMatchObject({ kind: "choice", multiple: false, minItems: 1 });
    expect(field).toHaveProperty("options", [
      { value: "to_airport", label: { en: "To the airport", ru: "В аэропорт" } },
      { value: "from_airport", label: { en: "from_airport" } }, // без подписи — сам код
    ]);
  });

  it("массив enum → выбор нескольких", () => {
    const field = only(
      planForm(
        schema(
          {
            tasks: {
              type: "array",
              minItems: 1,
              items: { type: "string", enum: ["towels", "water"] },
            },
          },
          ["tasks"],
        ),
        DEV,
      ),
    );
    expect(field).toMatchObject({ kind: "choice", multiple: true, minItems: 1 });
  });

  it("boolean → переключатель", () => {
    const field = only(planForm(schema({ urgent: { type: "boolean", default: false } }), DEV));
    expect(field).toMatchObject({ kind: "toggle", fallback: false });
  });

  it("поле comment → отдельный виджет комментария", () => {
    const field = only(planForm(schema({ comment: { type: "string", maxLength: 500 } }), DEV));
    expect(field).toMatchObject({ kind: "comment", required: false, maxLength: 500 });
  });

  it("обязательный comment — обычный текст, а не «приписка»", () => {
    const field = only(
      planForm(schema({ comment: { type: "string", maxLength: 500 } }, ["comment"]), DEV),
    );
    expect(field).toMatchObject({ kind: "text", required: true });
  });

  it("порядок полей берётся из x-order", () => {
    const plan = planForm(
      {
        type: "object",
        required: [],
        properties: {
          comment: { type: "string", maxLength: 500 },
          urgent: { type: "boolean" },
        },
        "x-order": ["urgent", "comment"],
      },
      DEV,
    );
    expect(plan.fields.map((field) => field.name)).toEqual(["urgent", "comment"]);
  });
});

describe("неподдерживаемое поле", () => {
  const cases: [string, Record<string, unknown>][] = [
    ["дробное число", { amount: { type: "number", minimum: 0, maximum: 10 } }],
    ["целое без границ", { count: { type: "integer" } }],
    ["слишком широкий диапазон", { year: { type: "integer", minimum: 1900, maximum: 2100 } }],
    ["неизвестный format", { email: { type: "string", format: "email" } }],
    ["вложенный объект", { address: { type: "object", properties: {} } }],
    ["массив без enum", { photos: { type: "array", items: { type: "string" } } }],
    ["поле без type", { mystery: { minimum: 1 } }],
  ];

  it.each(cases)("в dev роняет рендер: %s", (_name, properties) => {
    expect(() => planForm(schema(properties), DEV)).toThrow(UnsupportedFieldError);
  });

  it("в prod: необязательное поле выбрасывается, форма остаётся рабочей", () => {
    const plan = planForm(
      schema({ destination: { type: "string", maxLength: 200 }, photos: { type: "array" } }, [
        "destination",
      ]),
      PROD,
    );
    expect(plan.fields.map((field) => field.name)).toEqual(["destination"]);
    expect(plan.dropped).toHaveLength(1);
    expect(plan.unusable).toBe(false);
  });

  it("в prod: обязательное поле делает форму непригодной, а не «почти рабочей»", () => {
    const plan = planForm(schema({ amount: { type: "number" } }, ["amount"]), PROD);
    expect(plan.fields).toEqual([]);
    expect(plan.unusable).toBe(true);
  });

  it("схема без properties — ошибка сразу", () => {
    expect(() => planForm({ type: "object" }, PROD)).toThrow(UnsupportedFieldError);
  });
});

describe("значения и payload", () => {
  const taxi = planForm(
    schema(
      {
        destination: { type: "string", minLength: 2, maxLength: 200 },
        pickup_time: { type: "string", format: "date-time" },
        passengers: { type: "integer", minimum: 1, maximum: 8, default: 1 },
        comment: { type: "string", maxLength: 500 },
      },
      ["destination"],
    ),
    DEV,
  ).fields;

  it("начальные значения: умолчания схемы, время — «сейчас»", () => {
    expect(initialValues(taxi)).toEqual({
      destination: "",
      pickup_time: null,
      passengers: 1,
      comment: "",
    });
  });

  it("пустые необязательные поля не уезжают в payload", () => {
    const payload = toPayload(taxi, { ...initialValues(taxi), destination: "  Chorsu  " });
    expect(payload).toEqual({ destination: "Chorsu", passengers: 1 });
  });

  it("«сейчас» у необязательного времени — отсутствие ключа", () => {
    const payload = toPayload(taxi, { ...initialValues(taxi), destination: "Chorsu" });
    expect(payload).not.toHaveProperty("pickup_time");
  });

  it("«сейчас» у обязательного времени — текущий момент со смещением", () => {
    const fields = planForm(
      schema({ datetime: { type: "string", format: "date-time" } }, ["datetime"]),
      DEV,
    ).fields;
    const now = new Date("2026-09-24T01:30:00Z");
    const payload = toPayload(fields, { datetime: null }, now);
    expect(payload.datetime).toBe("2026-09-24T01:30:00.000Z");
  });

  it("выбранное время уезжает с зоной, а не в местном формате", () => {
    const payload = toPayload(taxi, {
      ...initialValues(taxi),
      destination: "Chorsu",
      pickup_time: "2026-09-24T06:30",
    });
    expect(payload.pickup_time).toMatch(/Z$|[+-]\d{2}:\d{2}$/);
    expect(payload.pickup_time).not.toBe("2026-09-24T06:30");
  });

  it("мультивыбор сохраняет порядок схемы, пустой — не отправляется", () => {
    const fields = planForm(
      schema(
        { tasks: { type: "array", items: { type: "string", enum: ["a", "b", "c"] } } },
        ["tasks"],
      ),
      DEV,
    ).fields;
    expect(toPayload(fields, { tasks: ["c", "a"] })).toEqual({ tasks: ["c", "a"] });
    expect(toPayload(fields, { tasks: [] })).toEqual({});
  });

  it("переключатель отправляется всегда — «нет» это тоже ответ", () => {
    const fields = planForm(schema({ urgent: { type: "boolean", default: false } }), DEV).fields;
    expect(toPayload(fields, { urgent: false })).toEqual({ urgent: false });
  });
});

describe("проверка перед отправкой", () => {
  const fields = planForm(
    schema(
      {
        destination: { type: "string", minLength: 3, maxLength: 200 },
        tasks: { type: "array", items: { type: "string", enum: ["a", "b"] }, minItems: 1 },
        topic: { type: "string", enum: ["x", "y"] },
      },
      ["destination", "tasks", "topic"],
    ),
    DEV,
  ).fields;

  it("пустые обязательные поля названы поимённо", () => {
    expect(validate(fields, { destination: "  ", tasks: [], topic: null })).toEqual({
      destination: "form.error.required",
      tasks: "form.error.chooseOne",
      topic: "form.error.required",
    });
  });

  it("слишком короткий текст — отдельная подсказка", () => {
    const errors = validate(fields, { destination: "ab", tasks: ["a"], topic: "x" });
    expect(errors).toEqual({ destination: "form.error.tooShort" });
  });

  it("заполненная форма ошибок не даёт", () => {
    expect(validate(fields, { destination: "Chorsu", tasks: ["a"], topic: "x" })).toEqual({});
  });
});
