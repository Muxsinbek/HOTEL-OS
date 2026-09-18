import { redirect } from "next/navigation";

import type { AdminRoom, PrintJob } from "@/lib/api";
import { requireStaff, serverGet } from "@/lib/api-server";

import RoomsAdmin from "./RoomsAdmin";

export default async function RoomsPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  await requireStaff(slug, { admin: true });
  const [rooms, jobs] = await Promise.all([
    serverGet<AdminRoom[]>("/api/v1/admin/rooms"),
    serverGet<PrintJob[]>("/api/v1/admin/rooms/qr-plates"),
  ]);
  if (rooms.status !== "ok" || jobs.status !== "ok") redirect(`/${slug}/app`);
  return <RoomsAdmin initialRooms={rooms.data} initialJobs={jobs.data} />;
}
