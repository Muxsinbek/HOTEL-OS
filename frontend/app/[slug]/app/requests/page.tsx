// Дашборд ресепшена. Первый экран рисует сервер: смена начинается с готовой доски,
// дальше её обновляет поток событий.
import { Board } from "@/app/[slug]/app/requests/Board";
import { requireStaff, serverGet } from "@/lib/api-server";
import { isLocale, type Locale } from "@/lib/locale";
import type { StaffRequest, StaffService } from "@/lib/requests-api";

export const dynamic = "force-dynamic";

export default async function RequestsPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const me = await requireStaff(slug);

  const [open, closed, services] = await Promise.all([
    serverGet<StaffRequest[]>("/api/v1/staff/requests?scope=open&limit=200"),
    serverGet<StaffRequest[]>("/api/v1/staff/requests?scope=closed_today"),
    serverGet<StaffService[]>("/api/v1/staff/services"),
  ]);
  const locale: Locale = isLocale(me.staff.locale) ? me.staff.locale : "ru";

  return (
    <Board
      slug={slug}
      locale={locale}
      initialOpen={open.status === "ok" ? open.data : []}
      initialClosed={closed.status === "ok" ? closed.data : []}
      services={services.status === "ok" ? services.data : []}
    />
  );
}
