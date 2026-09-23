"use client";

import { useI18n } from "@/lib/i18n";
import type { RequestStatus } from "@/lib/guest-api";

// Янтарный — только на «требует внимания»: новая заявка ещё не в работе.
const TONE: Record<RequestStatus, string> = {
  new: "bg-attention-soft text-attention border-attention/30",
  accepted: "bg-accent-soft text-accent border-accent/30",
  in_progress: "bg-accent-soft text-accent border-accent/30",
  done: "bg-ok-soft text-ok border-ok/30",
  cancelled: "bg-surface-2 text-muted border-border",
};

/**
 * live — бейдж текущей заявки: статус приезжает по SSE, поэтому это живая область,
 * и экранный диктор объявляет смену сам. В списке заявок бейджей много, и каждый
 * из них живой областью делать незачем.
 */
export function StatusBadge({ status, live }: { status: RequestStatus; live?: boolean }) {
  const { t } = useI18n();
  return (
    <span
      role={live ? "status" : undefined}
      aria-live={live ? "polite" : undefined}
      className={`inline-flex items-center rounded-full border px-3 py-1 text-sm font-semibold ${TONE[status]}`}
    >
      {t(`status.${status}`)}
    </span>
  );
}

export function StatusHint({ status }: { status: RequestStatus }) {
  const { t } = useI18n();
  return <p className="text-base text-muted">{t(`status.${status}.hint`)}</p>;
}
