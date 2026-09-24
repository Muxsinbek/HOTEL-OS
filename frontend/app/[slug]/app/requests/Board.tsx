"use client";

// Доска ресепшена: три колонки и две кнопки на заявку. Всё остальное — детали.
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { RequestCard } from "@/app/[slug]/app/requests/RequestCard";
import { ApiError } from "@/lib/api";
import type { Locale } from "@/lib/locale";
import type { RequestStatus, StaffRequest, StaffService } from "@/lib/requests-api";
import { requestsApi } from "@/lib/requests-api";
import { useNewRequestSound } from "@/lib/useNewRequestSound";
import { useStaffEvents } from "@/lib/useStaffEvents";

// Две заявки одного типа из одного номера подряд — скорее всего, гость нажал дважды.
const DUPLICATE_WINDOW_MS = 2 * 60 * 1000;
const TICK_MS = 30_000;

const IN_WORK: RequestStatus[] = ["accepted", "in_progress"];

type Props = {
  slug: string;
  initialOpen: StaffRequest[];
  initialClosed: StaffRequest[];
  services: StaffService[];
  locale: Locale;
};

function isToday(iso: string | null): boolean {
  if (!iso) return false;
  const date = new Date(iso);
  const now = new Date();
  return date.toDateString() === now.toDateString();
}

function duplicateIds(requests: StaffRequest[]): Set<string> {
  const found = new Set<string>();
  for (const first of requests) {
    for (const second of requests) {
      if (first.id === second.id) continue;
      if (first.room_id !== second.room_id || first.service_code !== second.service_code) continue;
      const apart = Math.abs(
        new Date(first.created_at).getTime() - new Date(second.created_at).getTime(),
      );
      if (apart <= DUPLICATE_WINDOW_MS) {
        found.add(first.id);
        found.add(second.id);
      }
    }
  }
  return found;
}

export function Board({ slug, initialOpen, initialClosed, services, locale }: Props) {
  const [open, setOpen] = useState(initialOpen);
  const [closed, setClosed] = useState(initialClosed);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [room, setRoom] = useState("");
  const [service, setService] = useState("");
  const sound = useNewRequestSound();

  // Время ожидания и просрочка пересчитываются сами: смена длинная, никто не перезагружает.
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);

  const schemas = useMemo(
    () => Object.fromEntries(services.map((item) => [item.code, item.form_schema])),
    [services],
  );

  const merge = useCallback((request: StaffRequest) => {
    const closedNow = request.status === "done" || request.status === "cancelled";
    setOpen((current) => {
      const without = current.filter((item) => item.id !== request.id);
      return closedNow
        ? without
        : [...without, request].sort((a, b) => a.created_at.localeCompare(b.created_at));
    });
    setClosed((current) => {
      const without = current.filter((item) => item.id !== request.id);
      return closedNow && isToday(request.closed_at) ? [request, ...without] : without;
    });
  }, []);

  const { live } = useStaffEvents({
    onSnapshot: (requests) => setOpen(requests),
    onEvent: (event) => {
      // Событие шины несёт только статус: карточку забираем целиком, чтобы показать
      // исполнителя, перевод и оценку без второго источника правды.
      void requestsApi
        .one(event.request_id)
        .then((request) => {
          merge(request);
          if (event.event === "request.created") sound.play();
        })
        .catch(() => undefined);
    },
  });

  const visible = useCallback(
    (requests: StaffRequest[]) =>
      requests.filter(
        (request) =>
          (room === "" || request.room_number.toLowerCase().includes(room.toLowerCase())) &&
          (service === "" || request.service_code === service),
      ),
    [room, service],
  );

  const duplicates = useMemo(() => duplicateIds(open), [open]);

  const transition = async (
    id: string,
    status: "accepted" | "done" | "cancelled",
    comment?: string,
  ) => {
    setBusy(id);
    setError(null);
    try {
      merge(await requestsApi.transition(id, status, comment));
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.code === "invalid_transition"
          ? "Статус уже изменили — обновите страницу"
          : "Не удалось изменить статус. Попробуйте ещё раз",
      );
    } finally {
      setBusy(null);
    }
  };

  const columns: { id: string; title: string; empty: string; items: StaffRequest[] }[] = [
    {
      id: "new",
      title: "Новые",
      empty: "Пусто — всё разобрано. Новая заявка появится здесь сама, со звуком.",
      items: visible(open.filter((request) => request.status === "new")),
    },
    {
      id: "in_work",
      title: "В работе",
      empty: "Никто ничего не ждёт.",
      items: visible(open.filter((request) => IN_WORK.includes(request.status))),
    },
    {
      id: "closed_today",
      title: "Закрыто сегодня",
      empty: "Сегодня ещё ничего не закрыли.",
      items: visible(closed),
    },
  ];

  return (
    <section className="flex flex-col gap-4">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-bold">Заявки</h1>
        <span
          className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
            live ? "bg-ok-soft text-ok" : "bg-surface-2 text-muted"
          }`}
        >
          {live ? "живая лента" : "переподключаемся…"}
        </span>

        <input
          aria-label="Фильтр по номеру комнаты"
          placeholder="Номер"
          value={room}
          onChange={(event) => setRoom(event.target.value)}
          className="min-h-11 w-28 rounded-xl border border-border bg-surface px-3"
        />
        <select
          aria-label="Фильтр по услуге"
          value={service}
          onChange={(event) => setService(event.target.value)}
          className="min-h-11 rounded-xl border border-border bg-surface px-3"
        >
          <option value="">Все услуги</option>
          {services.map((item) => (
            <option key={item.code} value={item.code}>
              {item.title[locale] ?? item.code}
            </option>
          ))}
        </select>

        <button
          type="button"
          onClick={sound.toggle}
          aria-pressed={sound.enabled}
          className="min-h-11 rounded-xl border border-border bg-surface px-3 text-sm font-medium"
        >
          {sound.enabled ? "🔔 Звук включён" : "🔕 Звук выключен"}
        </button>

        <Link
          href={`/${slug}/app/requests/history`}
          className="min-h-11 rounded-xl border border-border bg-surface px-3 py-2 text-sm font-medium"
        >
          История
        </Link>
      </header>

      {error && (
        <p role="alert" className="rounded-xl bg-danger-soft px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}

      {/* Подсказка про звук — плавающей плашкой, а не в шапке: исчезая, она не должна
          смещать кнопки. Первый клик по странице и так уходит на разблокировку звука,
          и если в этот момент шапка переложится, клик достанется не той кнопке. */}
      {sound.enabled && !sound.unlocked && (
        <p className="pointer-events-none fixed bottom-4 left-4 z-10 rounded-xl bg-attention-soft px-3 py-2 text-sm text-attention shadow">
          Нажмите в любом месте, чтобы включить звук
        </p>
      )}

      <div className="grid gap-4 md:grid-cols-3">
        {columns.map((column) => (
          <section key={column.id} data-column={column.id} className="flex flex-col gap-3">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-muted">
              {column.title} · {column.items.length}
            </h2>
            {column.items.length === 0 ? (
              <p className="rounded-2xl border border-dashed border-border px-3 py-6 text-center text-sm text-muted">
                {column.empty}
              </p>
            ) : (
              column.items.map((request) => (
                <RequestCard
                  key={request.id}
                  request={request}
                  schema={schemas[request.service_code]}
                  locale={locale}
                  now={now}
                  duplicate={duplicates.has(request.id)}
                  busy={busy === request.id}
                  onTransition={(id, status, comment) => void transition(id, status, comment)}
                />
              ))
            )}
          </section>
        ))}
      </div>
    </section>
  );
}
