"use client";

import { useState } from "react";

import { renderPayload, formatWaiting, waitingMinutes } from "@/lib/payload-view";
import type { StaffRequest } from "@/lib/requests-api";
import { pickText, type Locale } from "@/lib/locale";

export const OVERDUE_MINUTES = 10;

const STATUS_LABEL: Record<string, string> = {
  new: "Новая",
  accepted: "Принята",
  in_progress: "В работе",
  done: "Выполнена",
  cancelled: "Отменена",
};

const BUTTON =
  "min-h-11 rounded-xl px-4 text-base font-semibold transition-colors disabled:opacity-50";

export function RequestCard({
  request,
  schema,
  locale,
  now,
  duplicate,
  busy,
  onTransition,
}: {
  request: StaffRequest;
  schema: Record<string, unknown> | undefined;
  locale: Locale;
  now: number;
  duplicate: boolean;
  busy: boolean;
  onTransition: (id: string, status: "accepted" | "done" | "cancelled", comment?: string) => void;
}) {
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");

  const minutes = waitingMinutes(request.created_at, now);
  // Янтарный только здесь: новая заявка, которую не взяли 10 минут.
  const overdue = request.status === "new" && minutes >= OVERDUE_MINUTES;
  const rows = renderPayload(schema, request.payload, locale);
  const translated = request.translation?.fields ?? {};

  return (
    <article
      className={`rounded-2xl border bg-surface p-4 ${
        overdue ? "border-attention bg-attention-soft" : "border-border"
      }`}
      data-request-id={request.id}
      data-overdue={overdue ? "true" : "false"}
    >
      <header className="flex items-start justify-between gap-3">
        <div>
          <p className="text-2xl font-bold leading-none">{request.room_number}</p>
          <p className="mt-1 text-sm text-muted">
            {pickText(request.service_title, locale)} · №{request.number}
          </p>
        </div>
        <div className="text-right">
          <p className={`text-sm font-semibold ${overdue ? "text-attention" : "text-muted"}`}>
            {formatWaiting(minutes)}
          </p>
          {overdue && <p className="text-xs font-semibold text-attention">просрочено</p>}
        </div>
      </header>

      {duplicate && (
        <p className="mt-2 rounded-lg bg-surface-2 px-2 py-1 text-xs text-muted">
          возможно, дубль — рядом такая же заявка из этого номера
        </p>
      )}

      <dl className="mt-3 grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
        {rows.map((row) => (
          <div key={row.name} className="contents">
            <dt className="text-muted">{row.label}</dt>
            <dd>
              {row.value}
              {translated[row.name] && (
                <span className="mt-0.5 block text-muted italic">{translated[row.name]}</span>
              )}
            </dd>
          </div>
        ))}
      </dl>

      <footer className="mt-3 flex flex-wrap items-center gap-2">
        {request.assigned_staff_name && (
          <span className="text-xs text-muted">{request.assigned_staff_name}</span>
        )}
        {request.feedback && (
          <span className="text-sm" title="оценка гостя">
            {request.feedback === "up" ? "👍" : "👎"}
          </span>
        )}
        {(request.status === "done" || request.status === "cancelled") && (
          <span className="text-xs text-muted">{STATUS_LABEL[request.status]}</span>
        )}

        <span className="ml-auto flex flex-wrap gap-2">
          {request.status === "new" && (
            <button
              type="button"
              disabled={busy}
              onClick={() => onTransition(request.id, "accepted")}
              className={`${BUTTON} bg-accent text-on-accent`}
            >
              Принять
            </button>
          )}
          {(request.status === "new" ||
            request.status === "accepted" ||
            request.status === "in_progress") && (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => onTransition(request.id, "done")}
                className={`${BUTTON} bg-ok text-on-accent`}
              >
                Выполнено
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setCancelling((value) => !value)}
                className={`${BUTTON} border border-border bg-surface text-muted`}
              >
                Отменить
              </button>
            </>
          )}
        </span>
      </footer>

      {cancelling && (
        <div className="mt-3 rounded-xl border border-border bg-surface-2 p-3">
          <label className="block text-sm font-medium" htmlFor={`reason-${request.id}`}>
            Причина отмены — её увидит гость в истории
          </label>
          <input
            id={`reason-${request.id}`}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            className="mt-2 min-h-11 w-full rounded-lg border border-border bg-surface px-3"
            maxLength={500}
          />
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              disabled={busy || reason.trim().length < 3}
              onClick={() => {
                onTransition(request.id, "cancelled", reason.trim());
                setCancelling(false);
                setReason("");
              }}
              className={`${BUTTON} bg-danger text-on-accent`}
            >
              Отменить заявку
            </button>
            <button
              type="button"
              onClick={() => setCancelling(false)}
              className={`${BUTTON} border border-border bg-surface`}
            >
              Не отменять
            </button>
          </div>
        </div>
      )}
    </article>
  );
}
