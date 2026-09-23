"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { StatusBadge } from "@/components/guest/StatusBadge";
import type { GuestRequest } from "@/lib/guest-api";
import { useGuestEvents } from "@/lib/useGuestEvents";
import { useI18n, type I18nText } from "@/lib/i18n";

export function RequestList({
  initial,
  titles,
}: {
  initial: GuestRequest[];
  titles: Record<string, I18nText>;
}) {
  const { t, text, locale } = useI18n();
  const [requests, setRequests] = useState(initial);
  const [ended, setEnded] = useState(false);

  useGuestEvents({
    // Снимок применяется сразу: он и есть правда на момент подключения.
    onSnapshot: (items) =>
      setRequests((current) =>
        current.map((request) => {
          const fresh = items.find((item) => item.request_id === request.id);
          return fresh ? { ...request, status: fresh.status } : request;
        }),
      ),
    onStatus: (event) =>
      setRequests((current) =>
        current.map((request) =>
          request.id === event.request_id ? { ...request, status: event.status } : request,
        ),
      ),
    onSessionEnded: () => setEnded(true),
  });

  if (ended) {
    return <ErrorScreen titleKey="error.session.title" bodyKey="error.session.body" />;
  }

  if (requests.length === 0) {
    return (
      <section className="rounded-3xl border border-border bg-surface p-6 text-center">
        <h1 className="text-xl font-bold">{t("requests.empty.title")}</h1>
        <p className="mt-2 text-base text-muted">{t("requests.empty.body")}</p>
        <Link
          href="/g"
          className="mt-6 inline-flex min-h-touch items-center justify-center rounded-2xl bg-accent px-6 text-base font-semibold text-on-accent"
        >
          {t("requests.empty.action")}
        </Link>
      </section>
    );
  }

  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-2xl font-bold">{t("requests.heading")}</h1>
      <ul className="flex flex-col gap-3">
        {requests.map((request) => (
          <li key={request.id}>
            <Link
              href={`/g/requests/${request.id}`}
              className="flex min-h-touch flex-col gap-2 rounded-3xl border border-border bg-surface p-4 active:bg-surface-2"
            >
              <div className="flex items-center justify-between gap-3">
                <span className="text-lg font-semibold">
                  {text(titles[request.service_code]) || request.service_code}
                </span>
                <StatusBadge status={request.status} />
              </div>
              <span className="text-sm text-muted">
                {t("requests.number", { number: request.number })} ·{" "}
                {new Date(request.created_at).toLocaleString(locale, {
                  hour: "2-digit",
                  minute: "2-digit",
                  day: "numeric",
                  month: "short",
                })}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
