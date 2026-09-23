"use client";

// Шапка (отель, номер, язык) и нижняя навигация. Язык виден всегда: гость, открывший
// страницу на чужом языке, должен переключиться одним нажатием, а не искать настройки.
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useTransition } from "react";

import { guestApi } from "@/lib/guest-api";
import { LOCALES, useI18n, type Locale } from "@/lib/i18n";

const LOCALE_LABEL: Record<Locale, string> = { en: "EN", ru: "RU", uz: "UZ" };

export function GuestHeader({ hotel, room }: { hotel: string; room: string }) {
  const { t, locale } = useI18n();
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  const change = async (next: Locale) => {
    if (next === locale || pending) return;
    // Язык — свойство гостевой сессии на сервере: переживает перезагрузку и смену
    // устройства в номере, и его же увидит ресепшен в заявке.
    await guestApi.setLocale(next);
    startTransition(() => router.refresh());
  };

  return (
    <header className="sticky top-0 z-10 border-b border-border bg-surface/95 backdrop-blur">
      <div className="mx-auto flex w-full max-w-md items-center justify-between gap-3 px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-base font-semibold text-text">{hotel}</p>
          <p className="text-sm text-muted">{t("room.label", { number: room })}</p>
        </div>
        <div
          role="group"
          aria-label={t("language.label")}
          className="flex shrink-0 overflow-hidden rounded-xl border border-border"
        >
          {LOCALES.map((item) => (
            <button
              key={item}
              type="button"
              lang={item}
              aria-pressed={item === locale}
              onClick={() => void change(item)}
              className={`min-h-11 px-3 text-sm font-semibold ${
                item === locale ? "bg-accent text-on-accent" : "bg-surface text-muted"
              }`}
            >
              {LOCALE_LABEL[item]}
            </button>
          ))}
        </div>
      </div>
    </header>
  );
}

export function GuestNav() {
  const { t } = useI18n();
  const pathname = usePathname();
  const tabs = [
    { href: "/g", label: t("nav.services"), active: pathname === "/g" },
    {
      href: "/g/requests",
      label: t("nav.requests"),
      active: pathname.startsWith("/g/requests"),
    },
  ];

  return (
    <nav className="sticky bottom-0 border-t border-border bg-surface/95 backdrop-blur">
      <div className="mx-auto flex w-full max-w-md">
        {tabs.map((tab) => (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={tab.active ? "page" : undefined}
            className={`min-h-touch flex-1 px-4 py-3 text-center text-base font-semibold ${
              tab.active ? "text-accent" : "text-muted"
            }`}
          >
            {tab.label}
          </Link>
        ))}
      </div>
    </nav>
  );
}
