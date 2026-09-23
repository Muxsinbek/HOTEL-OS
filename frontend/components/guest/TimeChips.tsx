"use client";

// Время: три готовых ответа одним нажатием и «выбрать время» для остальных случаев.
// null — «сейчас»/«как можно скорее»: точное значение подставит отправка, чтобы
// заявка не уехала со временем, выбранным десять минут назад.
import { useState } from "react";

import { Chip } from "@/components/guest/Chips";
import { useI18n } from "@/lib/i18n";

const MINUTE = 60_000;

/** Локальное время в формате datetime-local (в нём нет зоны — её добавляет отправка). */
function toLocalInput(date: Date): string {
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * MINUTE);
  return shifted.toISOString().slice(0, 16);
}

export function TimeChips({
  value,
  onChange,
  labelledBy,
}: {
  value: string | null;
  onChange: (next: string | null) => void;
  labelledBy: string;
}) {
  const { t, locale } = useI18n();
  const [custom, setCustom] = useState(false);

  const pick = (minutes: number | null) => {
    setCustom(false);
    onChange(minutes === null ? null : toLocalInput(new Date(Date.now() + minutes * MINUTE)));
  };

  const preset = (minutes: number) =>
    value !== null && !custom && value === toLocalInput(new Date(Date.now() + minutes * MINUTE));

  const chosenLabel =
    value === null
      ? null
      : new Date(value).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });

  return (
    <div role="radiogroup" aria-labelledby={labelledBy} className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        <Chip selected={value === null} onClick={() => pick(null)}>
          {t("time.now")}
        </Chip>
        <Chip selected={preset(30)} onClick={() => pick(30)}>
          {t("time.in30")}
        </Chip>
        <Chip selected={preset(60)} onClick={() => pick(60)}>
          {t("time.in60")}
        </Chip>
        <Chip
          selected={custom}
          onClick={() => {
            setCustom(true);
            if (value === null) onChange(toLocalInput(new Date(Date.now() + 15 * MINUTE)));
          }}
        >
          {custom && chosenLabel ? t("time.chosen", { time: chosenLabel }) : t("time.other")}
        </Chip>
      </div>
      {custom && (
        <input
          type="datetime-local"
          className="min-h-touch w-full rounded-2xl border border-border bg-surface px-4 text-base text-text"
          value={value ?? ""}
          min={toLocalInput(new Date())}
          onChange={(event) => onChange(event.target.value || null)}
        />
      )}
    </div>
  );
}
