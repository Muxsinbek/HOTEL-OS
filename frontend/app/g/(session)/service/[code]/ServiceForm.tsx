"use client";

import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";

import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { SchemaForm } from "@/components/guest/SchemaForm";
import { ApiError, guestApi, newIdempotencyKey, type GuestService } from "@/lib/guest-api";
import {
  initialValues,
  planForm,
  toPayload,
  validate,
  type FormValues,
} from "@/lib/form-schema";
import { useI18n } from "@/lib/i18n";

type Failure =
  | { kind: "none" }
  | { kind: "network" }
  | { kind: "service" }
  | { kind: "session" }
  | { kind: "rate"; minutes: number };

export function ServiceForm({ service }: { service: GuestService }) {
  const { t, text } = useI18n();
  const router = useRouter();

  // В dev planForm бросает на первом же неподдерживаемом поле — это ошибка разработки,
  // и она должна быть видна сразу. В prod форма честно помечается непригодной.
  const plan = useMemo(() => planForm(service.form_schema), [service.form_schema]);
  const [values, setValues] = useState<FormValues>(() => initialValues(plan.fields));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sending, setSending] = useState(false);
  const [failure, setFailure] = useState<Failure>({ kind: "none" });

  // Ключ живёт до успешной отправки: повтор после обрыва сети не создаст вторую заявку.
  const idempotencyKey = useRef<string>(newIdempotencyKey());

  if (plan.unusable) {
    return (
      <ErrorScreen
        titleKey="error.service.title"
        bodyKey="error.service.body"
        action={{ labelKey: "error.toServices", href: "/g" }}
      />
    );
  }

  const change = (name: string, value: FormValues[string]) => {
    setValues((current) => ({ ...current, [name]: value }));
    setErrors((current) => {
      if (!(name in current)) return current;
      const next = { ...current };
      delete next[name];
      return next;
    });
    // Данные изменились — прежний ключ к ним больше не относится (иначе сервер
    // ответит idempotency_key_reused).
    if (failure.kind !== "none") {
      idempotencyKey.current = newIdempotencyKey();
      setFailure({ kind: "none" });
    }
  };

  const submit = async () => {
    const found = validate(plan.fields, values);
    setErrors(found);
    if (Object.keys(found).length > 0) return;

    setSending(true);
    setFailure({ kind: "none" });
    try {
      const created = await guestApi.create(
        service.code,
        toPayload(plan.fields, values),
        idempotencyKey.current,
      );
      router.replace(`/g/requests/${created.id}`);
      return;
    } catch (error) {
      if (!(error instanceof ApiError)) {
        setFailure({ kind: "network" }); // сеть отвалилась — ключ сохраняем, повтор безопасен
      } else if (error.status === 401) {
        setFailure({ kind: "session" });
      } else if (error.code === "service_unavailable") {
        setFailure({ kind: "service" });
      } else if (error.code === "rate_limited") {
        const seconds = Number(error.details.retry_after ?? 60);
        setFailure({ kind: "rate", minutes: Math.max(1, Math.ceil(seconds / 60)) });
      } else if (error.code === "invalid_payload") {
        setErrors(fieldErrors(error));
      } else {
        setFailure({ kind: "network" });
      }
    } finally {
      setSending(false);
    }
  };

  if (failure.kind === "session") {
    return <ErrorScreen titleKey="error.session.title" bodyKey="error.session.body" />;
  }
  if (failure.kind === "service") {
    return (
      <ErrorScreen
        titleKey="error.service.title"
        bodyKey="error.service.body"
        action={{ labelKey: "error.toServices", href: "/g" }}
      />
    );
  }
  if (failure.kind === "rate") {
    return (
      <ErrorScreen
        titleKey="error.rate.title"
        bodyKey="error.rate.body"
        bodyVars={{ minutes: failure.minutes }}
        action={{ labelKey: "error.toServices", href: "/g" }}
      />
    );
  }

  return (
    <section className="flex flex-col gap-6">
      <h1 className="text-2xl font-bold">{text(service.title)}</h1>

      <SchemaForm fields={plan.fields} values={values} errors={errors} onChange={change} />

      {failure.kind === "network" && (
        <div role="alert" className="rounded-2xl border border-border bg-danger-soft p-4">
          <p className="font-semibold text-danger">{t("error.network.title")}</p>
          <p className="mt-1 text-sm text-muted">{t("error.network.body")}</p>
        </div>
      )}

      <div className="flex flex-col gap-3">
        <button
          type="button"
          onClick={() => void submit()}
          disabled={sending}
          className="min-h-touch rounded-2xl bg-accent px-6 text-lg font-semibold text-on-accent disabled:opacity-60"
        >
          {sending
            ? t("form.sending")
            : failure.kind === "network"
              ? t("error.retry")
              : t("form.submit")}
        </button>
        <button
          type="button"
          onClick={() => router.push("/g")}
          className="min-h-touch rounded-2xl border border-border bg-surface px-6 text-base font-medium text-muted"
        >
          {t("form.back")}
        </button>
      </div>
    </section>
  );
}

/** details.errors бэкенда ([{path: "/destination", message}]) → ошибки по полям. */
function fieldErrors(error: ApiError): Record<string, string> {
  const raw = error.details.errors;
  if (!Array.isArray(raw)) return {};
  const result: Record<string, string> = {};
  for (const item of raw) {
    const path = (item as { path?: string }).path ?? "";
    const name = path.replace(/^\//, "").split("/")[0];
    if (name) result[name] = "form.error.required";
  }
  return result;
}
