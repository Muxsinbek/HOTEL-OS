import { requireStaff } from "@/lib/api-server";

const ROLE_LABELS: Record<string, string> = {
  hotel_admin: "Администратор отеля",
  reception: "Ресепшен",
};

export default async function StaffHome({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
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
  );
}
