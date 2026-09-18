"use client";

import { useState } from "react";

import { type HotelServiceItem, servicesApi } from "@/lib/api";

import ErrorNote, { describeError } from "../ErrorNote";

export default function ServicesAdmin({ initial }: { initial: HotelServiceItem[] }) {
  const [services, setServices] = useState(initial);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(code: string, body: { is_enabled: boolean; sort_order?: number }) {
    setBusy(code);
    setError(null);
    try {
      await servicesApi.update(code, body);
      setServices(await servicesApi.list());
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex max-w-2xl flex-col gap-4">
      <h1 className="text-xl font-semibold">Услуги для гостей</h1>
      <p className="text-sm text-neutral-600">
        Гость увидит только включённые услуги, в порядке сортировки.
      </p>
      <ErrorNote message={error} />
      <ul className="divide-y divide-neutral-100 rounded-xl border border-neutral-200 bg-white">
        {services.map((service) => (
          <li key={service.code} className="flex items-center gap-4 px-4 py-3 text-sm">
            <input
              type="checkbox"
              checked={service.is_enabled}
              disabled={busy !== null}
              onChange={() => save(service.code, { is_enabled: !service.is_enabled })}
              aria-label={`Включить ${service.title.ru ?? service.code}`}
            />
            <div className="flex-1">
              <p className="font-medium">{service.title.ru ?? service.code}</p>
              <p className="text-neutral-500">
                {service.title.en} · {service.title.uz}
              </p>
            </div>
            <label className="flex items-center gap-2 text-neutral-500">
              порядок
              <input
                type="number"
                min={0}
                max={1000}
                defaultValue={service.sort_order}
                disabled={busy !== null}
                onBlur={(e) => {
                  const value = Number(e.target.value);
                  if (value !== service.sort_order)
                    save(service.code, { is_enabled: service.is_enabled, sort_order: value });
                }}
                className="w-20 rounded-lg border border-neutral-300 px-2 py-1"
              />
            </label>
          </li>
        ))}
      </ul>
    </div>
  );
}
