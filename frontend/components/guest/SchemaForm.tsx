"use client";

// Рендер формы по плану из lib/form-schema: виджеты берутся из плана, ничего не
// додумывается. Всё, что план не смог разобрать, сюда уже не доходит.
import { ChipGroup, NumberChips } from "@/components/guest/Chips";
import { TimeChips } from "@/components/guest/TimeChips";
import { useI18n } from "@/lib/i18n";
import type { FormValues, Widget } from "@/lib/form-schema";

const FIELD_LABEL = "text-base font-semibold text-text";
const INPUT =
  "min-h-touch w-full rounded-2xl border border-border bg-surface px-4 py-3 text-base text-text " +
  "placeholder:text-muted";

export function SchemaForm({
  fields,
  values,
  errors,
  onChange,
}: {
  fields: Widget[];
  values: FormValues;
  errors: Record<string, string>;
  onChange: (name: string, value: FormValues[string]) => void;
}) {
  const { t, text } = useI18n();

  return (
    <div className="flex flex-col gap-6">
      {fields.map((field) => {
        const labelId = `field-${field.name}`;
        const error = errors[field.name];
        const value = values[field.name];
        return (
          <div key={field.name} className="flex flex-col gap-2">
            <div className="flex items-baseline gap-2">
              <span id={labelId} className={FIELD_LABEL}>
                {text(field.label)}
              </span>
              {!field.required && (
                <span className="text-sm text-muted">{t("form.optional")}</span>
              )}
            </div>

            {field.kind === "text" &&
              (field.multiline ? (
                <textarea
                  id={field.name}
                  aria-labelledby={labelId}
                  aria-invalid={Boolean(error)}
                  className={`${INPUT} min-h-32`}
                  maxLength={field.maxLength}
                  value={typeof value === "string" ? value : ""}
                  onChange={(event) => onChange(field.name, event.target.value)}
                />
              ) : (
                <input
                  id={field.name}
                  type="text"
                  inputMode="text"
                  aria-labelledby={labelId}
                  aria-invalid={Boolean(error)}
                  className={INPUT}
                  maxLength={field.maxLength}
                  value={typeof value === "string" ? value : ""}
                  onChange={(event) => onChange(field.name, event.target.value)}
                />
              ))}

            {field.kind === "comment" && (
              <textarea
                id={field.name}
                aria-labelledby={labelId}
                className={`${INPUT} min-h-24`}
                maxLength={field.maxLength}
                placeholder={t("form.comment.placeholder")}
                value={typeof value === "string" ? value : ""}
                onChange={(event) => onChange(field.name, event.target.value)}
              />
            )}

            {field.kind === "number" && (
              <NumberChips
                min={field.min}
                max={field.max}
                value={typeof value === "number" ? value : null}
                onChange={(next) => onChange(field.name, next)}
                labelledBy={labelId}
              />
            )}

            {field.kind === "time" && (
              <TimeChips
                value={typeof value === "string" ? value : null}
                onChange={(next) => onChange(field.name, next)}
                labelledBy={labelId}
              />
            )}

            {field.kind === "choice" && (
              <ChipGroup
                options={field.options.map((option) => ({
                  value: option.value,
                  label: text(option.label),
                }))}
                value={Array.isArray(value) || typeof value === "string" ? value : null}
                multiple={field.multiple}
                onChange={(next) => onChange(field.name, next)}
                labelledBy={labelId}
              />
            )}

            {field.kind === "toggle" && (
              <div role="group" aria-labelledby={labelId} className="flex gap-2">
                {[true, false].map((option) => (
                  <button
                    key={String(option)}
                    type="button"
                    aria-pressed={value === option}
                    onClick={() => onChange(field.name, option)}
                    className={`min-h-touch flex-1 rounded-2xl border px-4 text-base font-medium ${
                      value === option
                        ? "border-accent bg-accent text-on-accent"
                        : "border-border bg-surface text-text"
                    }`}
                  >
                    {t(option ? "toggle.yes" : "toggle.no")}
                  </button>
                ))}
              </div>
            )}

            {error && (
              <p role="alert" className="text-sm font-medium text-danger">
                {t(error)}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}
