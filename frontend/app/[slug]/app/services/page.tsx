import { redirect } from "next/navigation";

import type { HotelServiceItem } from "@/lib/api";
import { requireStaff, serverGet } from "@/lib/api-server";

import ServicesAdmin from "./ServicesAdmin";

export default async function ServicesPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  await requireStaff(slug, { admin: true });
  const services = await serverGet<HotelServiceItem[]>("/api/v1/admin/services");
  if (services.status !== "ok") redirect(`/${slug}/app`);
  return <ServicesAdmin initial={services.data} />;
}
