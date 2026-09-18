"use client";

import { ApiError } from "@/lib/api";

const MESSAGES: Record<string, string> = {
  conflict: "Конфликт с текущим состоянием",
  not_found: "Не найдено (возможно, уже удалено)",
  forbidden: "Недостаточно прав",
  weak_password: "Пароль не подходит под политику",
  invalid_room_numbers: "Не удалось разобрать номера",
  validation_error: "Проверьте введённые данные",
  rate_limited: "Слишком много запросов, подождите минуту",
  not_authenticated: "Сессия истекла — войдите заново",
};

export function describeError(err: unknown): string {
  if (!(err instanceof ApiError)) return "Сервер недоступен, попробуйте позже";
  const base = MESSAGES[err.code] ?? "Ошибка";
  return `${base}: ${err.message}`;
}

export default function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
      {message}
    </p>
  );
}
