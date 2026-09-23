"use client";

import { useEffect, useRef, useState } from "react";

import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { ApiError, guestApi } from "@/lib/guest-api";
import { useI18n, type Locale } from "@/lib/i18n";

type State = "working" | "invalid-link" | "invalid-qr" | "offline";

export function ExchangeToken({
  token,
  valid,
  locale,
}: {
  token: string;
  valid: boolean;
  locale: Locale;
}) {
  const { t } = useI18n();
  const [state, setState] = useState<State>(valid ? "working" : "invalid-link");
  const started = useRef(false);

  useEffect(() => {
    if (!valid || started.current) return;
    started.current = true;

    // Сначала стираем токен из адреса, только потом идём в сеть: так он не попадёт
    // ни в историю браузера, ни в Referer запроса, ни в скриншот экрана «секунду».
    window.history.replaceState(null, "", "/g");

    void (async () => {
      try {
        await guestApi.startSession(token, locale);
        // Полная навигация, а не router.push: свежий серверный рендер меню и
        // гарантированное отсутствие записи с токеном в истории.
        window.location.replace("/g");
      } catch (error) {
        if (error instanceof ApiError) setState("invalid-qr");
        else setState("offline");
      }
    })();
  }, [token, valid, locale]);

  if (state === "invalid-link") {
    return <ErrorScreen titleKey="error.link.title" bodyKey="error.link.body" />;
  }
  if (state === "invalid-qr") {
    // Отозванный QR, чужой/неизвестный токен и заблокированный отель API намеренно
    // не различает — гостю в любом случае к ресепшену.
    return <ErrorScreen titleKey="error.reception.title" bodyKey="error.reception.body" />;
  }
  if (state === "offline") {
    return (
      <ErrorScreen
        titleKey="error.network.title"
        bodyKey="error.session.body"
        action={{ labelKey: "error.retry", onClick: () => window.location.reload() }}
      />
    );
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-bg px-4 text-text">
      <p className="text-base text-muted" role="status">
        {t("form.sending")}
      </p>
    </main>
  );
}
