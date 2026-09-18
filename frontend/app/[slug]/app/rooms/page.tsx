import { redirect } from "next/navigation";

import type { AdminRoom } from "@/lib/api";
import { requireStaff, serverGet } from "@/lib/api-server";

import RoomsAdmin from "./RoomsAdmin";

export default async function RoomsPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  await requireStaff(slug, { admin: true });
  const rooms = await serverGet<AdminRoom[]>("/api/v1/admin/rooms");
  if (rooms.status !== "ok") redirect(`/${slug}/app`);
  return <RoomsAdmin initialRooms={rooms.data} />;
}
