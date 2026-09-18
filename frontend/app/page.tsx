import { getHealth, getReady } from "@/lib/api-server";

export const dynamic = "force-dynamic";

function Dot({ ok }: { ok: boolean }) {
  return (
    <span
      className={`inline-block h-2.5 w-2.5 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`}
    />
  );
}

export default async function Page() {
  const [health, ready] = await Promise.all([getHealth(), getReady()]);
  const apiOk = health?.status === "ok";
  const checks = ready?.checks ?? {};

  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 px-6 py-16">
      <div>
        <p className="text-xs font-medium uppercase tracking-widest text-neutral-500">
          Phase 1 · Skeleton
        </p>
        <h1 className="mt-1 text-3xl font-semibold tracking-tight">HotelOS</h1>
        <p className="mt-2 text-neutral-600">
          Digital Concierge for Hotels — локальное окружение.
        </p>
      </div>

      <div className="rounded-xl border border-neutral-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-neutral-500">Статус сервисов</h2>
        <ul className="mt-3 space-y-2 text-sm">
          <li className="flex items-center justify-between">
            <span className="flex items-center gap-2">
              <Dot ok={apiOk} /> API
            </span>
            <span className="font-mono text-neutral-500">
              {apiOk ? `v${health?.version} · ${health?.environment}` : "недоступен"}
            </span>
          </li>
          {Object.entries(checks).map(([name, value]) => (
            <li key={name} className="flex items-center justify-between">
              <span className="flex items-center gap-2">
                <Dot ok={value === "ok"} /> {name}
              </span>
              <span className="font-mono text-neutral-500">{value}</span>
            </li>
          ))}
          {Object.keys(checks).length === 0 && (
            <li className="text-neutral-500">readyz не ответил — API ещё поднимается?</li>
          )}
        </ul>
      </div>

      <div className="rounded-xl border border-neutral-200 bg-white p-5 text-sm shadow-sm">
        <h2 className="text-sm font-semibold text-neutral-500">Дальше</h2>
        <ol className="mt-3 list-decimal space-y-1 pl-4 text-neutral-700">
          <li>
            Swagger:{" "}
            <a className="underline" href="http://localhost:8000/docs">
              localhost:8000/docs
            </a>
          </li>
          <li>Phase 2 — схема БД, миграции, RLS</li>
          <li>Phase 3 — аутентификация и RBAC</li>
        </ol>
      </div>
    </main>
  );
}
