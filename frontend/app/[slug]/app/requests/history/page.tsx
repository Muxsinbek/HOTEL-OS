import { History } from "@/app/[slug]/app/requests/history/History";
import { requireStaff, serverGet } from "@/lib/api-server";
import { isLocale, type Locale } from "@/lib/locale";
import type { HistoryPage, StaffService } from "@/lib/requests-api";

export const dynamic = "force-dynamic";

export default async function RequestHistoryPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const me = await requireStaff(slug);
  const [page, services] = await Promise.all([
    serverGet<HistoryPage>("/api/v1/staff/requests/history?limit=30"),
    serverGet<StaffService[]>("/api/v1/staff/services"),
  ]);
  const locale: Locale = isLocale(me.staff.locale) ? me.staff.locale : "ru";

  return (
    <History
      slug={slug}
      locale={locale}
      initial={page.status === "ok" ? page.data : { items: [], next_cursor: null }}
      services={services.status === "ok" ? services.data : []}
    />
  );
}
