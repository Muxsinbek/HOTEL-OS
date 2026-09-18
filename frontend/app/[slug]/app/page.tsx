<<<<<<< HEAD
import { requireStaff } from "@/lib/api-server";
=======
import { redirect } from "next/navigation";

import { getMe } from "@/lib/api-server";

import LogoutButton from "./LogoutButton";

export const dynamic = "force-dynamic";
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

const ROLE_LABELS: Record<string, string> = {
  hotel_admin: "Администратор отеля",
  reception: "Ресепшен",
};

export default async function StaffHome({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
<<<<<<< HEAD
  const me = await requireStaff(slug);

  return (
    <dl className="grid max-w-xl grid-cols-[max-content_1fr] gap-x-6 gap-y-2 rounded-xl border border-neutral-200 bg-white p-5 text-sm shadow-sm">
      <dt className="text-neutral-500">Роль</dt>
      <dd>{ROLE_LABELS[me.staff.role] ?? me.staff.role}</dd>
      <dt className="text-neutral-500">Email</dt>
      <dd>{me.staff.email}</dd>
      <dt className="text-neutral-500">Отель</dt>
      <dd>
        {me.hotel.name} <span className="font-mono text-neutral-500">({me.hotel.slug})</span>
      </dd>
    </dl>
=======
  const result = await getMe();
  if (result.status === "unauthenticated") redirect(`/${slug}/login`);

  const { me } = result;
  // Сессия принадлежит конкретному отелю: чужой slug в URL ведёт в свой отель.
  if (me.hotel.slug !== slug) redirect(`/${me.hotel.slug}/app`);

  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col gap-6 px-6 py-16">
      <div>
        <p className="text-xs font-medium uppercase tracking-widest text-neutral-500">
          {me.hotel.name}
        </p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">{me.staff.full_name}</h1>
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2 rounded-xl border border-neutral-200 bg-white p-5 text-sm shadow-sm">
        <dt className="text-neutral-500">Роль</dt>
        <dd>{ROLE_LABELS[me.staff.role] ?? me.staff.role}</dd>
        <dt className="text-neutral-500">Email</dt>
        <dd>{me.staff.email}</dd>
        <dt className="text-neutral-500">Отель</dt>
        <dd>
          {me.hotel.name} <span className="font-mono text-neutral-500">({me.hotel.slug})</span>
        </dd>
      </dl>
      <LogoutButton slug={slug} />
    </main>
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
  );
}
