// Меню услуг. Рисуется на сервере: гостю на 3G не нужно ждать JS, чтобы увидеть,
// чем ему могут помочь.
import Link from "next/link";

import { ServiceIcon } from "@/components/guest/ServiceIcon";
import { guestContext, guestServices, localeOf, messagesFor } from "@/lib/guest-server";
import { format, pickText, type Locale, type Messages } from "@/lib/locale";

export default async function MenuPage() {
  const [context, services] = await Promise.all([guestContext(), guestServices()]);
  if (context.status === "no-session" || services.status === "no-session") return null; // покажет layout

  const locale: Locale = localeOf(context.data);
  const { messages, fallback } = messagesFor(locale);
  const t = (key: string, vars?: Record<string, string | number>) =>
    format((messages as Messages)[key] ?? fallback[key] ?? key, vars);

  if (services.data.length === 0) {
    return (
      <section className="rounded-3xl border border-border bg-surface p-6">
        <h1 className="text-xl font-bold">{t("menu.empty.title")}</h1>
        <p className="mt-2 text-base text-muted">{t("menu.empty.body")}</p>
      </section>
    );
  }

  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-2xl font-bold">{t("menu.heading")}</h1>
      <ul className="flex flex-col gap-3">
        {services.data.map((service) => (
          <li key={service.code}>
            <Link
              href={`/g/service/${service.code}`}
              className="flex min-h-touch items-center gap-4 rounded-3xl border border-border bg-surface p-4 active:bg-surface-2"
            >
              <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-accent-soft text-accent">
                <ServiceIcon name={service.icon} />
              </span>
              <span className="min-w-0">
                <span className="block text-lg font-semibold text-text">
                  {pickText(service.title, locale)}
                </span>
                <span className="block text-sm text-muted">
                  {pickText(service.description, locale)}
                </span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
