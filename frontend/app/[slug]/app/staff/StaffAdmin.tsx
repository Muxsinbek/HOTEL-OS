"use client";

import { type FormEvent, useState } from "react";

import { type StaffMember, type StaffRole, staffApi } from "@/lib/api";

import ErrorNote, { describeError } from "../ErrorNote";

const ROLE_LABELS: Record<StaffRole, string> = {
  hotel_admin: "Администратор",
  reception: "Ресепшен",
};
const button =
  "rounded-lg border border-neutral-300 px-3 py-1.5 text-sm disabled:opacity-50 hover:bg-neutral-100";

function isLocked(member: StaffMember): boolean {
  return member.locked_until !== null && new Date(member.locked_until) > new Date();
}

export default function StaffAdmin({
  initial,
  currentStaffId,
}: {
  initial: StaffMember[];
  currentStaffId: string;
}) {
  const [staff, setStaff] = useState(initial);
  const [form, setForm] = useState({ email: "", full_name: "", role: "reception" as StaffRole });
  const [secret, setSecret] = useState<{ who: string; password: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setStaff(await staffApi.list());
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  function onCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    run(async () => {
      const result = await staffApi.create(form);
      if (result.temporary_password)
        setSecret({ who: result.staff.email, password: result.temporary_password });
      setForm({ email: "", full_name: "", role: "reception" });
    });
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Сотрудники</h1>

      <form onSubmit={onCreate} className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm">
          Email
          <input
            type="email"
            required
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
            className="w-64 rounded-lg border border-neutral-300 px-3 py-1.5"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Имя
          <input
            required
            value={form.full_name}
            onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            className="w-56 rounded-lg border border-neutral-300 px-3 py-1.5"
          />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          Роль
          <select
            value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value as StaffRole })}
            className="rounded-lg border border-neutral-300 px-3 py-1.5"
          >
            <option value="reception">Ресепшен</option>
            <option value="hotel_admin">Администратор</option>
          </select>
        </label>
        <button
          type="submit"
          disabled={busy}
          className="rounded-lg bg-neutral-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Добавить
        </button>
      </form>

      {secret && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm">
          <p>
            Временный пароль для <b>{secret.who}</b>:{" "}
            <code className="rounded bg-white px-1.5 py-0.5 font-mono">{secret.password}</code>
          </p>
          <p className="mt-1 text-neutral-600">
            Передайте его лично — больше он нигде не показывается. При первом входе система
            потребует задать свой пароль; до этого сотрудник не сможет работать.
          </p>
          <button type="button" className={`${button} mt-2`} onClick={() => setSecret(null)}>
            Скрыть
          </button>
        </div>
      )}
      <ErrorNote message={error} />

      <table className="w-full text-left text-sm">
        <thead className="border-b border-neutral-200 text-neutral-500">
          <tr>
            <th className="py-2">Сотрудник</th>
            <th>Роль</th>
            <th>Статус</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {staff.map((member) => {
            const self = member.id === currentStaffId;
            return (
              <tr key={member.id} className="border-b border-neutral-100 align-top">
                <td className="py-2">
                  <p className="font-medium">
                    {member.full_name} {self && <span className="text-neutral-500">(вы)</span>}
                  </p>
                  <p className="text-neutral-500">{member.email}</p>
                </td>
                <td className="py-2">
                  <select
                    value={member.role}
                    disabled={busy || self}
                    onChange={(e) =>
                      run(async () => {
                        await staffApi.update(member.id, { role: e.target.value as StaffRole });
                      })
                    }
                    className="rounded-lg border border-neutral-300 px-2 py-1"
                  >
                    {Object.entries(ROLE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </td>
                <td className="py-2">
                  {!member.is_active
                    ? "выключен"
                    : isLocked(member)
                      ? "вход заблокирован"
                      : member.must_change_password
                        ? "ждёт смены пароля"
                        : "активен"}
                </td>
                <td className="flex flex-wrap justify-end gap-2 py-2">
                  {isLocked(member) && (
                    <button
                      type="button"
                      disabled={busy}
                      className={button}
                      onClick={() =>
                        run(async () => {
                          await staffApi.action(member.id, "unlock");
                        })
                      }
                    >
                      Разблокировать
                    </button>
                  )}
                  {!self && (
                    <>
                      <button
                        type="button"
                        disabled={busy}
                        className={button}
                        onClick={() =>
                          run(async () => {
                            await staffApi.action(
                              member.id,
                              member.is_active ? "deactivate" : "activate",
                            );
                          })
                        }
                      >
                        {member.is_active ? "Выключить" : "Включить"}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        className={button}
                        onClick={() => {
                          if (!confirm(`Сбросить пароль ${member.email}? Все его сессии завершатся.`))
                            return;
                          run(async () => {
                            const result = await staffApi.resetPassword(member.id);
                            if (result.temporary_password)
                              setSecret({ who: member.email, password: result.temporary_password });
                          });
                        }}
                      >
                        Сбросить пароль
                      </button>
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
