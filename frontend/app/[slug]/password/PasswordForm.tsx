"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { ApiError, authApi } from "@/lib/api";

const REASONS: Record<string, string> = {
  too_short: "не короче 10 символов",
  too_long: "не длиннее 128 символов",
  too_common: "слишком распространённый — такие подбирают первыми",
  matches_email: "не должен совпадать с email",
  same_as_current: "должен отличаться от текущего",
};

function describe(err: unknown): string {
  if (!(err instanceof ApiError)) return "Сервер недоступен. Попробуйте позже.";
  if (err.code === "invalid_credentials") return "Текущий пароль указан неверно.";
  if (err.code === "rate_limited") return "Слишком много попыток. Подождите и попробуйте снова.";
  if (err.code === "weak_password") {
    const reasons = (err.details.reasons as string[] | undefined) ?? [];
    return `Пароль ${reasons.map((r) => REASONS[r] ?? r).join("; ")}.`;
  }
  return "Не удалось сменить пароль.";
}

const input = "rounded-lg border border-neutral-300 px-3 py-2";

export default function PasswordForm({ slug, forced }: { slug: string; forced: boolean }) {
  const router = useRouter();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (next !== repeat) {
      setError("Новый пароль и повтор не совпадают.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      await authApi.changePassword(current, next);
      router.replace(`/${slug}/app`);
      router.refresh();
    } catch (err) {
      setError(describe(err));
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <label className="flex flex-col gap-1 text-sm">
        {forced ? "Пароль, который выдал администратор" : "Текущий пароль"}
        <input
          type="password"
          name="current_password"
          autoComplete="current-password"
          required
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
          className={input}
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Новый пароль (не короче 10 символов)
        <input
          type="password"
          name="new_password"
          autoComplete="new-password"
          required
          minLength={10}
          value={next}
          onChange={(e) => setNext(e.target.value)}
          className={input}
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Повторите новый пароль
        <input
          type="password"
          name="repeat_password"
          autoComplete="new-password"
          required
          value={repeat}
          onChange={(e) => setRepeat(e.target.value)}
          className={input}
        />
      </label>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={pending}
        className="rounded-lg bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
      >
        {pending ? "Сохраняем…" : "Сохранить пароль"}
      </button>
      {!forced && (
        <Link href={`/${slug}/app`} className="text-center text-sm text-neutral-500 underline">
          Отмена
        </Link>
      )}
    </form>
  );
}
