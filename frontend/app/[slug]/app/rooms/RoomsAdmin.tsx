"use client";

import { type FormEvent, useState } from "react";

import { type AdminRoom, type PrintJob, roomsApi, saveBlob } from "@/lib/api";

import ErrorNote, { describeError } from "../ErrorNote";

const button =
  "rounded-lg border border-neutral-300 px-3 py-1.5 text-sm disabled:opacity-50 hover:bg-neutral-100";
const primary =
  "rounded-lg bg-neutral-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50";

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleDateString("ru-RU") : "—";
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function RoomsAdmin({
  initialRooms,
  initialJobs,
}: {
  initialRooms: AdminRoom[];
  initialJobs: PrintJob[];
}) {
  const [rooms, setRooms] = useState(initialRooms);
  const [jobs, setJobs] = useState(initialJobs);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [numbers, setNumbers] = useState("");
  const [floor, setFloor] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const message = await action();
      if (message) setNotice(message);
      const [freshRooms, freshJobs] = await Promise.all([roomsApi.list(), roomsApi.printJobs()]);
      setRooms(freshRooms);
      setJobs(freshJobs);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function print(roomIds: string[] | null, rotate: boolean) {
    const { blob, filename, headers } = await roomsApi.printPlates(roomIds, rotate);
    saveBlob(blob, filename);
    setSelected(new Set());
    const skipped = Number(headers.get("X-Skipped-Count") ?? 0);
    return (
      `Напечатано табличек: ${headers.get("X-Plates-Count")}` +
      (skipped ? `, пропущено номеров с действующим QR: ${skipped}` : "")
    );
  }

  function onBulkCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    run(async () => {
      const result = await roomsApi.bulkCreate(numbers, floor === "" ? null : Number(floor));
      setNumbers("");
      return (
        `Создано номеров: ${result.created.length}` +
        (result.skipped.length ? `, уже были: ${result.skipped.join(", ")}` : "")
      );
    });
  }

  async function redownload(job: PrintJob) {
    const { blob, filename, headers } = await roomsApi.redownload(job.id);
    saveBlob(blob, filename);
    const excluded = Number(headers.get("X-Excluded-Count") ?? 0);
    return (
      `Повторно скачано табличек: ${headers.get("X-Plates-Count")}` +
      (excluded ? `; ${excluded} пропущено — их QR с тех пор перевыпущены или отозваны` : "")
    );
  }

  const withoutQr = rooms.filter((r) => r.is_active && !r.qr_issued_at).length;

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Номера и QR</h1>

      <form onSubmit={onBulkCreate} className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm">
          Номера (диапазоны через запятую)
          <input
            value={numbers}
            onChange={(e) => setNumbers(e.target.value)}
            placeholder="101-120, 201-220, 301"
            required
            className="w-80 rounded-lg border border-neutral-300 px-3 py-1.5"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Этаж (пусто — по номеру)
          <input
            value={floor}
            onChange={(e) => setFloor(e.target.value)}
            inputMode="numeric"
            className="w-32 rounded-lg border border-neutral-300 px-3 py-1.5"
          />
        </label>
        <button type="submit" disabled={busy} className={primary}>
          Добавить
        </button>
      </form>

      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          disabled={busy || withoutQr === 0}
          className={primary}
          onClick={() => run(() => print(null, false))}
        >
          Напечатать QR для номеров без QR ({withoutQr})
        </button>
        <button
          type="button"
          disabled={busy || selected.size === 0}
          className={button}
          onClick={() => {
            if (
              confirm(
                `Перевыпустить QR для ${selected.size} номеров? Старые таблички перестанут работать.`,
              )
            )
              run(() => print([...selected], true));
          }}
        >
          Перевыпустить и напечатать выбранные ({selected.size})
        </button>
      </div>

      <ErrorNote message={error} />
      {notice && <p className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</p>}

      {jobs.length > 0 && (
        <section className="rounded-xl border border-neutral-200 bg-white p-4 text-sm">
          <h2 className="font-medium">Задания печати за 24 часа</h2>
          <p className="mt-1 text-neutral-500">
            Принтер зажевал лист или файл закрыли — скачайте тот же PDF ещё раз, без перевыпуска
            QR. Ссылка действует 24 часа с момента печати.
          </p>
          <ul className="mt-3 divide-y divide-neutral-100">
            {jobs.map((job) => (
              <li key={job.id} className="flex items-center justify-between gap-3 py-2">
                <span>
                  {formatTime(job.created_at)} · табличек: {job.plates}
                  <span className="text-neutral-500"> · до {formatTime(job.expires_at)}</span>
                </span>
                <button
                  type="button"
                  disabled={busy}
                  className={button}
                  onClick={() => run(() => redownload(job))}
                >
                  Скачать ещё раз
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <table className="w-full text-left text-sm">
        <thead className="border-b border-neutral-200 text-neutral-500">
          <tr>
            <th className="py-2" />
            <th>Номер</th>
            <th>Этаж</th>
            <th>QR выпущен</th>
            <th>Статус</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rooms.map((room) => (
            <tr key={room.id} className="border-b border-neutral-100">
              <td className="py-2">
                <input
                  type="checkbox"
                  checked={selected.has(room.id)}
                  disabled={!room.is_active}
                  onChange={() => toggle(room.id)}
                  aria-label={`Выбрать ${room.number}`}
                />
              </td>
              <td className="font-medium">{room.number}</td>
              <td>{room.floor ?? "—"}</td>
              <td>{formatDate(room.qr_issued_at)}</td>
              <td>{room.is_active ? "активен" : "выключен"}</td>
              <td className="flex flex-wrap justify-end gap-2 py-2">
                {room.qr_issued_at && (
                  <button
                    type="button"
                    disabled={busy}
                    className={button}
                    onClick={() => {
                      if (confirm(`Отозвать QR номера ${room.number}? Табличка перестанет работать.`))
                        run(() => roomsApi.revokeQr(room.id).then(() => "QR отозван"));
                    }}
                  >
                    Отозвать QR
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  className={button}
                  onClick={() =>
                    run(() => roomsApi.update(room.id, { is_active: !room.is_active }).then(() => {}))
                  }
                >
                  {room.is_active ? "Выключить" : "Включить"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  className={button}
                  onClick={() => {
                    if (confirm(`Удалить номер ${room.number}?`))
                      run(() => roomsApi.remove(room.id).then(() => "Номер удалён"));
                  }}
                >
                  Удалить
                </button>
              </td>
            </tr>
          ))}
          {rooms.length === 0 && (
            <tr>
              <td colSpan={6} className="py-6 text-center text-neutral-500">
                Номеров пока нет — добавьте диапазон выше.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
