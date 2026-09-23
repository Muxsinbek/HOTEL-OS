// Общий каркас страниц гостя с сессией. Нет сессии — экран «обратитесь на ресепшен»
// вместо редиректа: редирект увёл бы на страницу, которая тоже требует сессию.
import type { ReactNode } from "react";

import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { GuestHeader, GuestNav } from "@/components/guest/GuestChrome";
import { browserLocale, guestContext, localeOf, messagesFor } from "@/lib/guest-server";
import { I18nProvider } from "@/lib/i18n";

export default async function GuestLayout({ children }: { children: ReactNode }) {
  const result = await guestContext();

  if (result.status === "no-session") {
    const locale = await browserLocale();
    const { messages, fallback } = messagesFor(locale);
    return (
      <I18nProvider locale={locale} messages={messages} fallback={fallback}>
        <ErrorScreen titleKey="error.session.title" bodyKey="error.session.body" />
      </I18nProvider>
    );
  }

  const context = result.data;
  const locale = localeOf(context);
  const { messages, fallback } = messagesFor(locale);

  return (
    <I18nProvider locale={locale} messages={messages} fallback={fallback}>
      <div lang={locale} className="flex min-h-screen flex-col bg-bg text-text">
        <GuestHeader hotel={context.hotel.name} room={context.room.number} />
        <div className="mx-auto w-full max-w-md flex-1 px-4 py-5">{children}</div>
        <GuestNav />
      </div>
    </I18nProvider>
  );
}
