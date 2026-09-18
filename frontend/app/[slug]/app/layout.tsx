import Link from "next/link";
import type { ReactNode } from "react";

import { requireStaff } from "@/lib/api-server";

import LogoutButton from "./LogoutButton";

export const dynamic = "force-dynamic";

export default async function StaffLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const me = await requireStaff(slug);
  const isAdmin = me.staff.role === "hotel_admin";
  const base = `/${slug}/app`;

  return (
    <div className="mx-auto flex min-h-screen max-w-5xl flex-col gap-6 px-6 py-8">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-neutral-200 pb-4">
        <div>
          <p className="text-xs font-medium uppercase tracking-widest text-neutral-500">
            {me.hotel.name}
          </p>
          <p className="font-medium">{me.staff.full_name}</p>
        </div>
        <nav className="flex flex-wrap gap-4 text-sm">
          <Link href={base} className="underline-offset-4 hover:underline">
            Главная
          </Link>
          <Link href={`/${slug}/password`} className="underline-offset-4 hover:underline">
            Сменить пароль
          </Link>
          {isAdmin && (
            <>
              <Link href={`${base}/rooms`} className="underline-offset-4 hover:underline">
                Номера и QR
              </Link>
              <Link href={`${base}/services`} className="underline-offset-4 hover:underline">
                Услуги
              </Link>
              <Link href={`${base}/staff`} className="underline-offset-4 hover:underline">
                Сотрудники
              </Link>
            </>
          )}
        </nav>
        <LogoutButton slug={slug} />
      </header>
      <main>{children}</main>
    </div>
  );
}
