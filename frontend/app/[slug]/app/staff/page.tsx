import { redirect } from "next/navigation";

import type { StaffMember } from "@/lib/api";
import { requireStaff, serverGet } from "@/lib/api-server";

import StaffAdmin from "./StaffAdmin";

export default async function StaffPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const me = await requireStaff(slug, { admin: true });
  const staff = await serverGet<StaffMember[]>("/api/v1/admin/staff");
  if (staff.status !== "ok") redirect(`/${slug}/app`);
  return <StaffAdmin initial={staff.data} currentStaffId={me.staff.id} />;
}
