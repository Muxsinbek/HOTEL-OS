"use client";

// Экран ошибки — такой же экран, как happy path, а не красная строчка внизу формы.
// Текст говорит, что делать дальше: «обратитесь на ресепшен», а не «401 Unauthorized».
import Link from "next/link";
import type { ReactNode } from "react";

import { useI18n } from "@/lib/i18n";

export function ErrorScreen({
  titleKey,
  bodyKey,
  bodyVars,
  action,
  children,
}: {
  titleKey: string;
  bodyKey: string;
  bodyVars?: Record<string, string | number>;
  action?: { labelKey: string; href?: string; onClick?: () => void };
  children?: ReactNode;
}) {
  const { t } = useI18n();
  const actionClass =
    "min-h-touch inline-flex items-center justify-center rounded-2xl bg-accent px-6 " +
    "text-base font-semibold text-on-accent";

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-md flex-col justify-center gap-4 bg-bg px-4 py-10 text-text">
      <div className="rounded-3xl border border-border bg-surface p-6">
        <h1 className="text-2xl font-bold">{t(titleKey)}</h1>
        <p className="mt-3 text-base leading-relaxed text-muted">{t(bodyKey, bodyVars)}</p>
        {action && (
          <div className="mt-6">
            {action.href ? (
              <Link href={action.href} className={actionClass}>
                {t(action.labelKey)}
              </Link>
            ) : (
              <button type="button" onClick={action.onClick} className={actionClass}>
                {t(action.labelKey)}
              </button>
            )}
          </div>
        )}
        {children}
      </div>
    </main>
  );
}
