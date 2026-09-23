"use client";

import { useState } from "react";

import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { StatusBadge, StatusHint } from "@/components/guest/StatusBadge";
import { ApiError, guestApi, type GuestRequestDetail } from "@/lib/guest-api";
import { useGuestEvents } from "@/lib/useGuestEvents";
import { useI18n, type I18nText } from "@/lib/i18n";

const CLOSED = new Set(["done", "cancelled"]);

export function RequestDetail({
  initial,
  title,
}: {
  initial: GuestRequestDetail;
  title: I18nText | undefined;
}) {
  const { t, text, locale } = useI18n();
  const [request, setRequest] = useState(initial);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [ended, setEnded] = useState(false);
  const [cancelLate, setCancelLate] = useState(false);

  const { live } = useGuestEvents({
    onSnapshot: (items) => {
      const fresh = items.find((item) => item.request_id === request.id);
      if (fresh) setRequest((current) => ({ ...current, status: fresh.status }));
    },
    onStatus: (event) => {
      if (event.request_id !== request.id) return;
      setRequest((current) => ({
        ...current,
        status: event.status,
        history: [...current.history, { status: event.status, at: event.at }],
      }));
    },
    onSessionEnded: () => setEnded(true),
  });

  if (ended) {
    return <ErrorScreen titleKey="error.session.title" bodyKey="error.session.body" />;
  }
  if (cancelLate) {
    return (
      <ErrorScreen
        titleKey="error.cancelLate.title"
        bodyKey="error.cancelLate.body"
        action={{ labelKey: "nav.requests", href: "/g/requests" }}
      />
    );
  }

  const cancel = async () => {
    setBusy(true);
    try {
      const updated = await guestApi.cancel(request.id);
      setRequest((current) => ({ ...current, status: updated.status, closed_at: updated.closed_at }));
      setConfirming(false);
    } catch (error) {
      if (error instanceof ApiError && error.code === "invalid_transition") setCancelLate(true);
      else if (error instanceof ApiError && error.status === 401) setEnded(true);
    } finally {
      setBusy(false);
    }
  };

  const rate = async (rating: "up" | "down") => {
    setBusy(true);
    try {
      setRequest(await guestApi.rate(request.id, rating));
    } catch {
      // Оценка — не то, ради чего стоит показывать гостю экран ошибки.
      setRequest((current) => ({ ...current, feedback: rating }));
    } finally {
      setBusy(false);
    }
  };

  const closed = CLOSED.has(request.status);
  const buttonBase = "min-h-touch flex-1 rounded-2xl border px-4 text-base font-semibold";

  return (
    <section className="flex flex-col gap-5">
      <div className="rounded-3xl border border-border bg-surface p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold">
              {text(title) || request.service_code}
            </h1>
            <p className="mt-1 text-sm text-muted">
              {t("requests.number", { number: request.number })}
            </p>
          </div>
          <StatusBadge status={request.status} live />
        </div>
        <div className="mt-4">
          <StatusHint status={request.status} />
          <p className="mt-1 text-xs text-muted">{live ? t("detail.live") : t("detail.offline")}</p>
        </div>
      </div>

      {request.status === "new" && !confirming && (
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className={`${buttonBase} border-border bg-surface text-muted`}
        >
          {t("detail.cancel")}
        </button>
      )}
      {request.status === "new" && confirming && (
        <div className="rounded-3xl border border-border bg-surface p-4">
          <p className="text-base font-semibold">{t("detail.cancelConfirm")}</p>
          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={() => void cancel()}
              disabled={busy}
              className={`${buttonBase} border-danger bg-danger-soft text-danger disabled:opacity-60`}
            >
              {busy ? t("detail.cancelling") : t("detail.cancel")}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className={`${buttonBase} border-border bg-surface text-text`}
            >
              {t("detail.cancelKeep")}
            </button>
          </div>
        </div>
      )}

      {closed && (
        <div className="rounded-3xl border border-border bg-surface p-5">
          {request.feedback ? (
            <p className="text-base text-muted">
              {request.feedback === "up" ? "👍" : "👎"} {t("detail.feedback.thanks")}
            </p>
          ) : (
            <>
              <p className="text-base font-semibold">{t("detail.feedback.question")}</p>
              <div className="mt-3 flex gap-2">
                <button
                  type="button"
                  onClick={() => void rate("up")}
                  disabled={busy}
                  className={`${buttonBase} border-border bg-surface disabled:opacity-60`}
                >
                  👍 {t("detail.feedback.up")}
                </button>
                <button
                  type="button"
                  onClick={() => void rate("down")}
                  disabled={busy}
                  className={`${buttonBase} border-border bg-surface disabled:opacity-60`}
                >
                  👎 {t("detail.feedback.down")}
                </button>
              </div>
            </>
          )}
        </div>
      )}

      <div className="rounded-3xl border border-border bg-surface p-5">
        <h2 className="text-base font-semibold">{t("detail.history")}</h2>
        <ol className="mt-3 flex flex-col gap-2">
          {request.history.map((item, index) => (
            <li key={`${item.status}-${index}`} className="flex items-center justify-between gap-3">
              <span className="text-base">{t(`status.${item.status}`)}</span>
              <span className="text-sm tabular-nums text-muted">
                {new Date(item.at).toLocaleTimeString(locale, {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </span>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
