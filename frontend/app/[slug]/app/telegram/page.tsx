import { TelegramPanel } from "@/app/[slug]/app/telegram/TelegramPanel";
import { requireStaff, serverGet } from "@/lib/api-server";
import type { TelegramState } from "@/lib/requests-api";

export const dynamic = "force-dynamic";

export default async function TelegramPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const me = await requireStaff(slug);
  const state = await serverGet<TelegramState>("/api/v1/staff/telegram");

  return (
    <TelegramPanel
      isAdmin={me.staff.role === "hotel_admin"}
      initial={state.status === "ok" ? state.data : { chats: [], me_linked: false }}
    />
  );
}
