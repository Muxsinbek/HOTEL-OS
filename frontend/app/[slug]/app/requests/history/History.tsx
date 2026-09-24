"use client";

// История заявок. Курсорная пагинация, а не «страница N»: пока смотришь вчерашний
// день, приходят новые заявки, и нумерация страниц разъезжается.
import Link from "next/link";
import { useCallback, useMemo, useState } from "react";

import { renderPayload } from "@/lib/payload-view";
import { pickText, type Locale } from "@/lib/locale";
import type { HistoryPage, StaffRequest, StaffService } from "@/lib/requests-api";
import { requestsApi } from "@/lib/requests-api";

const STATUS_LABEL: Record<string, string> = {
  new: "Новая",
  accepted: "Принята",
  in_progress: "В работе",
  done: "Выполнена",
  cancelled: "Отменена",
};

export function History({
  slug,
  initial,
  services,
  locale,
}: {
  slug: string;
  initial: HistoryPage;
  services: StaffService[];
  locale: Locale;
}) {
  const [page, setPage] = useState(initial);
  const [room, setRoom] = useState("");
  const [service, setService] = useState("");
  const [loading, setLoading] = useState(false);

  const schemas = useMemo(
    () => Object.fromEntries(services.map((item) => [item.code, item.form_schema])),
    [services],
  );

  const reload = useCallback(
    async (nextRoom: string, nextService: string) => {
      setLoading(true);
      try {
        setPage(
          await requestsApi.history({ room: nextRoom, service_code: nextService, limit: 30 }),
        );
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  const more = async () => {
    if (!page.next_cursor) return;
    setLoading(true);
    try {
      const next = await requestsApi.history({
        cursor: page.next_cursor,
        room,
        service_code: service,
        limit: 30,
      });
      setPage({ items: [...page.items, ...next.items], next_cursor: next.next_cursor });
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="flex flex-col gap-4">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-bold">История заявок</h1>
        <input
          aria-label="Фильтр по номеру комнаты"
          placeholder="Номер"
          value={room}
          onChange={(event) => {
            setRoom(event.target.value);
            void reload(event.target.value, service);
          }}
          className="min-h-11 w-28 rounded-xl border border-border bg-surface px-3"
        />
        <select
          aria-label="Фильтр по услуге"
          value={service}
          onChange={(event) => {
            setService(event.target.value);
            void reload(room, event.target.value);
          }}
          className="min-h-11 rounded-xl border border-border bg-surface px-3"
        >
          <option value="">Все услуги</option>
          {services.map((item) => (
            <option key={item.code} value={item.code}>
              {item.title[locale] ?? item.code}
            </option>
          ))}
        </select>
        <Link
          href={`/${slug}/app/requests`}
          className="min-h-11 rounded-xl border border-border bg-surface px-3 py-2 text-sm font-medium"
        >
          К доске
        </Link>
      </header>

      {page.items.length === 0 ? (
        <p className="rounded-2xl border border-dashed border-border px-3 py-8 text-center text-sm text-muted">
          Заявок с такими условиями нет.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {page.items.map((request: StaffRequest) => (
            <li
              key={request.id}
              className="rounded-2xl border border-border bg-surface px-4 py-3 text-sm"
            >
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-lg font-bold">{request.room_number}</span>
                <span className="font-medium">{pickText(request.service_title, locale)}</span>
                <span className="text-muted">№{request.number}</span>
                <span className="text-muted">
                  {new Date(request.created_at).toLocaleString(locale)}
                </span>
                <span className="ml-auto font-semibold">{STATUS_LABEL[request.status]}</span>
                {request.feedback && <span>{request.feedback === "up" ? "👍" : "👎"}</span>}
              </div>
              <p className="mt-1 text-muted">
                {renderPayload(schemas[request.service_code], request.payload, locale)
                  .map((row) => `${row.label}: ${row.value}`)
                  .join(" · ")}
              </p>
              {request.assigned_staff_name && (
                <p className="text-xs text-muted">Исполнитель: {request.assigned_staff_name}</p>
              )}
            </li>
          ))}
        </ul>
      )}

      {page.next_cursor && (
        <button
          type="button"
          onClick={() => void more()}
          disabled={loading}
          className="min-h-11 self-start rounded-xl border border-border bg-surface px-4 font-medium disabled:opacity-50"
        >
          {loading ? "Загружаем…" : "Показать ещё"}
        </button>
      )}
    </section>
  );
}
