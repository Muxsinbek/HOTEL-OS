"use client";

// Чипсы — основной элемент ввода: палец, одно нажатие, никакой клавиатуры.
// Один компонент на три случая: выбор одного, выбор нескольких, да/нет.
import type { ReactNode } from "react";

export const CHIP_BASE =
  "min-h-touch rounded-2xl border px-4 py-3 text-base font-medium transition-colors " +
  "active:scale-[0.99] disabled:opacity-50";

export function Chip({
  selected,
  onClick,
  children,
  pressed,
  label,
}: {
  selected: boolean;
  onClick: () => void;
  children: ReactNode;
  /** true — кнопка-переключатель (aria-pressed), иначе вариант выбора (aria-checked). */
  pressed?: boolean;
  label?: string;
}) {
  const aria = pressed ? { "aria-pressed": selected } : { role: "radio", "aria-checked": selected };
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      {...aria}
      className={`${CHIP_BASE} ${
        selected
          ? "border-accent bg-accent text-on-accent"
          : "border-border bg-surface text-text hover:bg-surface-2"
      }`}
    >
      {children}
    </button>
  );
}

export function ChipGroup({
  options,
  value,
  multiple,
  onChange,
  labelledBy,
}: {
  options: { value: string; label: string }[];
  value: string | string[] | null;
  multiple: boolean;
  onChange: (next: string | string[] | null) => void;
  labelledBy: string;
}) {
  const chosen = new Set(Array.isArray(value) ? value : value ? [value] : []);
  const toggle = (option: string) => {
    if (!multiple) {
      onChange(chosen.has(option) ? null : option);
      return;
    }
    const next = new Set(chosen);
    if (next.has(option)) next.delete(option);
    else next.add(option);
    // Порядок вариантов — как в схеме, а не как нажимали: так payload предсказуем.
    onChange(options.map((item) => item.value).filter((item) => next.has(item)));
  };

  return (
    <div
      role={multiple ? "group" : "radiogroup"}
      aria-labelledby={labelledBy}
      className="flex flex-wrap gap-2"
    >
      {options.map((option) => (
        <Chip
          key={option.value}
          selected={chosen.has(option.value)}
          pressed={multiple}
          onClick={() => toggle(option.value)}
        >
          {option.label}
        </Chip>
      ))}
    </div>
  );
}

export function NumberChips({
  min,
  max,
  value,
  onChange,
  labelledBy,
}: {
  min: number;
  max: number;
  value: number | null;
  onChange: (next: number) => void;
  labelledBy: string;
}) {
  const values = Array.from({ length: max - min + 1 }, (_, index) => min + index);
  return (
    <div role="radiogroup" aria-labelledby={labelledBy} className="flex flex-wrap gap-2">
      {values.map((item) => (
        <Chip key={item} selected={value === item} onClick={() => onChange(item)}>
          <span className="inline-block min-w-6 text-center tabular-nums">{item}</span>
        </Chip>
      ))}
    </div>
  );
}
