"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { ApiError, authApi } from "@/lib/api";

const MESSAGES: Record<string, string> = {
  invalid_credentials: "Неверный email или пароль.",
  account_locked: "Слишком много неудачных попыток. Вход временно заблокирован.",
  rate_limited: "Слишком много запросов. Подождите минуту и попробуйте снова.",
  validation_error: "Проверьте email и пароль.",
};

function retryHint(error: ApiError): string {
  const seconds = Number(error.details.retry_after);
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const minutes = Math.ceil(seconds / 60);
  return minutes > 1 ? ` Повторите через ${minutes} мин.` : " Повторите через минуту.";
}

export default function LoginForm({ slug }: { slug: string }) {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const result = await authApi.login(slug, email, password);
      router.replace(result.must_change_password ? `/${slug}/password` : `/${slug}/app`);
      router.refresh();
    } catch (err) {
      if (err instanceof ApiError) {
        setError((MESSAGES[err.code] ?? "Не удалось войти.") + retryHint(err));
      } else {
        setError("Сервер недоступен. Попробуйте позже.");
      }
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <label className="flex flex-col gap-1 text-sm">
        Email
        <input
          type="email"
          name="email"
          autoComplete="username"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="rounded-lg border border-neutral-300 px-3 py-2"
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Пароль
        <input
          type="password"
          name="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="rounded-lg border border-neutral-300 px-3 py-2"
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
        {pending ? "Входим…" : "Войти"}
      </button>
    </form>
  );
}
