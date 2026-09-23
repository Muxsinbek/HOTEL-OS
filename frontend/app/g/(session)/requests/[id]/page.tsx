import { RequestDetail } from "@/app/g/(session)/requests/[id]/RequestDetail";
import { ErrorScreen } from "@/components/guest/ErrorScreen";
import { guestRequest, guestServices } from "@/lib/guest-server";

export default async function RequestPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let detail;
  try {
    detail = await guestRequest(id);
  } catch {
    // 404: заявка другого заезда или чужой сессии — для гостя это одно и то же.
    return (
      <ErrorScreen
        titleKey="error.notFound.title"
        bodyKey="error.notFound.body"
        action={{ labelKey: "nav.requests", href: "/g/requests" }}
      />
    );
  }
  if (detail.status === "no-session") return null; // покажет layout

  const services = await guestServices();
  const title =
    services.status === "ok"
      ? services.data.find((service) => service.code === detail.data.service_code)?.title
      : undefined;

  return <RequestDetail initial={detail.data} title={title} />;
}
