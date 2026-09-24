"use client";

// Привязка Telegram: код на 15 минут, который админ уносит в группу отеля.
import { useState } from "react";

import { ApiError } from "@/lib/api";
import type { LinkCode, TelegramState } from "@/lib/requests-api";
import { telegramApi } from "@/lib/requests-api";

const BUTTON = "min-h-11 rounded-xl px-4 font-semibold";

function CodeBox({ code, hint }: { code: LinkCode; hint: string }) {
  const expires = new Date(code.expires_at).toLocaleTimeString("ru", {
    hour: "2-digit",
    minute: "2-digit",
  });
  return (
    <div className="mt-3 rounded-xl border border-accent bg-accent-soft p-4">
      <p className="text-sm text-muted">{hint}</p>
      <p className="mt-2 select-all font-mono text-2xl font-bold tracking-widest">
        {code.command}
      </p>
      <p className="mt-1 text-xs text-muted">Код действует до {expires}, одноразовый.</p>
    </div>
  );
}

export function TelegramPanel({
  initial,
  isAdmin,
}: {
  initial: TelegramState;
  isAdmin: boolean;
}) {
  const [state, setState] = useState(initial);
  const [groupCode, setGroupCode] = useState<LinkCode | null>(null);
  const [meCode, setMeCode] = useState<LinkCode | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (action: () => Promise<void>) => {
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(
        failure instanceof ApiError ? failure.message : "Не получилось. Попробуйте ещё раз",
      );
    }
  };

  return (
    <section className="flex max-w-2xl flex-col gap-6">
      <h1 className="text-xl font-bold">Telegram</h1>
      {error && (
        <p role="alert" className="rounded-xl bg-danger-soft px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}

      {isAdmin && (
        <article className="rounded-2xl border border-border bg-surface p-4">
          <h2 className="font-semibold">Группа отеля</h2>
          <p className="mt-1 text-sm text-muted">
            Добавьте бота в рабочую группу ресепшена и отправьте туда команду с кодом.
            Заявки начнут приходить в эту группу с кнопками «Принял» и «Выполнено».
          </p>
          <button
            type="button"
            className={`${BUTTON} mt-3 bg-accent text-on-accent`}
            onClick={() => void run(async () => setGroupCode(await telegramApi.linkCode()))}
          >
            Получить код для группы
          </button>
          {groupCode && <CodeBox code={groupCode} hint="Отправьте в группу:" />}

          <ul className="mt-4 flex flex-col gap-2 text-sm">
            {state.chats.filter((chat) => chat.is_active).length === 0 && (
              <li className="text-muted">Группа пока не привязана.</li>
            )}
            {state.chats
              .filter((chat) => chat.is_active)
              .map((chat) => (
                <li
                  key={chat.id}
                  className="flex items-center justify-between gap-3 rounded-xl border border-border px-3 py-2"
                >
                  <span>
                    {chat.title ?? "группа"}{" "}
                    <span className="font-mono text-xs text-muted">{chat.chat_id}</span>
                  </span>
                  <button
                    type="button"
                    className={`${BUTTON} border border-border text-muted`}
                    onClick={() =>
                      void run(async () => setState(await telegramApi.unlink(chat.id)))
                    }
                  >
                    Отвязать
                  </button>
                </li>
              ))}
          </ul>
        </article>
      )}

      <article className="rounded-2xl border border-border bg-surface p-4">
        <h2 className="font-semibold">Мой аккаунт</h2>
        <p className="mt-1 text-sm text-muted">
          {state.me_linked
            ? "Аккаунт привязан: нажатия кнопок в группе подписываются вашим именем."
            : "Пока не привязан — нажатия будут от имени отеля. Отправьте команду в группу со своего аккаунта."}
        </p>
        <button
          type="button"
          className={`${BUTTON} mt-3 border border-border bg-surface`}
          onClick={() => void run(async () => setMeCode(await telegramApi.meCode()))}
        >
          {state.me_linked ? "Перепривязать аккаунт" : "Получить код для себя"}
        </button>
        {meCode && <CodeBox code={meCode} hint="Отправьте в группу со своего аккаунта:" />}
      </article>
    </section>
  );
}
